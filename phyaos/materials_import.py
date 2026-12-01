"""Import local materials artifacts and qualify a discovery dataset with provenance."""

from collections import Counter
from copy import deepcopy
import csv
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
import math
from pathlib import Path, PurePosixPath
import re
from stat import S_ISREG

from .autoresearch import json_digest
from .materials_vasp import (
    assess_convergence, parse_incar, parse_kpoints, parse_oszicar, parse_outcar, parse_structure,
)


ENERGY_KINDS = ("free", "sigma_zero", "without_entropy")
ENERGY_TOLERANCE_EV = 2e-5
PARENT_METRIC_ATOL_ANGSTROM2 = 1e-5
PARENT_METRIC_RTOL = 1e-7
HASH = re.compile(r"[0-9a-fA-F]{64}\Z")
PARSERS = {
    "poscar": parse_structure, "contcar": parse_structure, "incar": parse_incar,
    "kpoints": parse_kpoints, "oszicar": parse_oszicar, "outcar": parse_outcar,
}
ARTIFACTS = (*PARSERS, "energy_table", "wannier_hr", "wannier_wsvec", "wannier_win", "wannier_wout")
NONPHYSICAL_INCAR_TAGS = {"SYSTEM", "NCORE", "KPAR", "NWRITE", "LCHARG", "LWAVE"}


def _text(value, field):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{field} must be nonempty text without leading or trailing space")
    return value


def _object(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def _artifact_path(root, value):
    label = _text(value, "artifact path")
    relative = PurePosixPath(label)
    if relative.is_absolute() or any(part in ("", ".", "..") for part in label.split("/")) or any(
        character in label for character in (":", "\\", "\x00")
    ):
        raise ValueError("Use a relative artifact path within the local data root")
    path = root.joinpath(*relative.parts).resolve()
    if not path.is_relative_to(root):
        raise ValueError("The relative artifact path resolves outside the local data root")
    return label, path


def _read_artifacts(specification, root):
    _object(specification, "artifacts")
    if set(specification) - set(ARTIFACTS):
        raise ValueError("Unknown artifact role in manifest")
    records, texts = {}, {}
    for role, item in specification.items():
        item = _object(item, f"{role} artifact")
        label, path = _artifact_path(root, item.get("path"))
        record = {"path": label}
        records[role] = record
        expected = item.get("sha256")
        if expected is not None and (not isinstance(expected, str) or not HASH.fullmatch(expected)):
            raise ValueError(f"{role} sha256 must be 64 hexadecimal characters")
        try:
            if not S_ISREG(path.stat().st_mode):
                record["status"] = "unreadable"
                continue
            data = path.read_bytes()
        except FileNotFoundError:
            record["status"] = "missing"
            continue
        except (IsADirectoryError, PermissionError):
            record["status"] = "unreadable"
            continue
        digest = sha256(data).hexdigest()
        record.update(sha256=digest, bytes=len(data), status="read")
        if expected is not None and digest != expected.lower():
            record.update(status="hash_mismatch", expected_sha256=expected.lower())
        elif role in PARSERS or role in ("energy_table", "wannier_hr"):
            try:
                texts[role] = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                record["status"] = "invalid_encoding"
    return records, texts


def _matrix(value, field, *, integer=False):
    if not isinstance(value, list) or len(value) != 3 or any(not isinstance(row, list) or len(row) != 3 for row in value):
        raise ValueError(f"{field} must be a 3-by-3 matrix")
    for row in value:
        for component in row:
            if (integer and type(component) is not int) or type(component) not in (int, float) or not math.isfinite(component):
                raise ValueError(f"{field} has an invalid matrix entry")
    if integer:
        if _integer_determinant(value) == 0:
            raise ValueError(f"{field} must be nonsingular")
        return deepcopy(value)
    return [[float(component) or 0.0 for component in row] for row in value]


def _integer_determinant(matrix):
    (a, b, c), (d, e, f), (g, h, i) = matrix
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)


def _inferred_parent(initial, matrix):
    import numpy as np

    if initial is None or matrix is None:
        return None, None
    try:
        with np.errstate(over="raise", invalid="raise"):
            cell = np.linalg.solve(np.asarray(matrix, dtype=float), initial["cell_angstrom"])
            metric = cell @ cell.T
    except (FloatingPointError, OverflowError, np.linalg.LinAlgError):
        return None, None
    if not np.isfinite(metric).all():
        return None, None
    return cell.tolist(), metric.tolist()


def _consistent_parent_metrics(rows):
    import numpy as np

    metrics = np.asarray([row["provenance"]["inferred_parent_metric_angstrom2"] for row in rows])
    lower = metrics.min(axis=0)
    upper = metrics.max(axis=0)
    allowance = PARENT_METRIC_ATOL_ANGSTROM2 + PARENT_METRIC_RTOL * np.maximum(np.abs(lower), np.abs(upper))
    with np.errstate(over="ignore"):
        return bool(np.all(upper - lower <= allowance))


def _structure_metadata(sample, stage):
    metadata = deepcopy(_object(sample.get("structure", {}), "structure metadata"))
    for key in ("parent_id", "equivalence_id"):
        if key in metadata:
            _text(metadata[key], key)
    if "supercell_matrix" in metadata:
        metadata["supercell_matrix"] = _matrix(metadata["supercell_matrix"], "supercell_matrix", integer=True)
    if "strain" in metadata:
        metadata["strain"] = _matrix(metadata["strain"], "strain")
    if stage == "relaxed":
        metadata["analysis_vacancies_fractional"] = metadata.get("relaxed_vacancies_fractional")
    else:
        metadata["analysis_vacancies_fractional"] = metadata.get("vacancies_fractional")
    return metadata


def _check_wannier(text):
    try:
        from ._wannier_checker.check import check
    except ModuleNotFoundError as error:
        if error.name != f"{__package__}._wannier_checker":
            raise
        path = Path(__file__).resolve().parents[1] / "skills/materials/tight-binding-analysis/scripts/check.py"
        if not path.is_file():
            return {"status": "unknown", "reason": "Wannier90 checker is unavailable in this installation"}
        spec = spec_from_file_location("_phyaos_wannier_check", path)
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        check = module.check
    try:
        result = check({"hr_text": text})
    except ValueError:
        return {"status": "invalid", "reason": "Malformed Wannier90 Hamiltonian"}
    if result["status"] == "fail":
        result["status"] = "invalid"
    return result


def _table_energy(text, mapping):
    mapping = _object(mapping, "energy_table_row")
    key = _text(mapping.get("id_column"), "energy table ID column")
    value = _text(mapping.get("energy_column"), "energy table energy column")
    identifier = _text(mapping.get("id"), "energy table row ID")
    kind = mapping.get("energy_kind")
    if kind not in ENERGY_KINDS or key == value or mapping.get("unit") != "eV/cell":
        raise ValueError("Energy table rows require a supported energy kind and eV/cell unit")
    rows = csv.DictReader(StringIO(text), strict=True)
    columns = rows.fieldnames or []
    if len(columns) != len(set(columns)) or key not in columns or value not in columns:
        raise ValueError("Energy table has ambiguous or missing columns")
    matching = [row for row in rows if row[key] == identifier]
    if len(matching) != 1 or None in matching[0] or matching[0][value] is None:
        raise ValueError("Energy table must contain exactly one complete matching row")
    energy = float(matching[0][value])
    if not math.isfinite(energy):
        raise ValueError("Energy table value must be finite")
    return {kind: energy}


def _energies(parsed, table):
    outcar = parsed.get("outcar", {}).get("energies_ev", {})
    steps = parsed.get("oszicar", {}).get("steps", [])
    oszicar = {kind: steps[-1][kind] for kind in ("free", "sigma_zero")} if steps else {}
    sources = {"outcar": outcar, "oszicar": oszicar, "energy_table": table}
    merged, conflicts = {}, []
    for kind in ENERGY_KINDS:
        values = [items[kind] for items in sources.values() if kind in items]
        if values:
            if max(values) - min(values) > ENERGY_TOLERANCE_EV:
                conflicts.append(f"energy_conflict:{kind}")
            else:
                merged[kind] = values[0]
    return merged, sources, conflicts


def _parsed_artifacts(records, texts, mapping):
    parsed = {}
    for role, parser in PARSERS.items():
        if role in texts:
            try:
                parsed[role] = parser(texts[role])
                records[role]["status"] = "parsed"
            except ValueError:
                records[role]["status"] = "invalid_format"
    if "energy_table" in texts:
        try:
            parsed["energy_table"] = _table_energy(texts["energy_table"], mapping)
            records["energy_table"]["status"] = "parsed"
        except (csv.Error, ValueError):
            records["energy_table"]["status"] = "invalid_format"
    return parsed


def _comparison_signature(protocol, metadata, parsed, geometry):
    if not geometry or not all(metadata.get(key) is not None for key in ("parent_id", "strain", "supercell_matrix")):
        return None
    potentials = protocol.get("potentials")
    composition = Counter(site["element"] for site in geometry["sites"])
    if not isinstance(potentials, dict) or set(potentials) != set(composition) or not all(
        isinstance(value, str) and value.strip() for value in potentials.values()
    ) or not all(isinstance(protocol.get(label), str) and protocol[label].strip() for label in ("vasp_version", "functional")):
        return None
    if "incar" not in parsed or "kpoints" not in parsed:
        return None
    return json_digest({
        "protocol": protocol, "composition": dict(composition), "parent_id": metadata["parent_id"],
        "supercell_multiplicity": abs(_integer_determinant(metadata["supercell_matrix"])),
        "strain": metadata["strain"], "incar": {key: value for key, value in parsed["incar"].items()
                                                if key not in NONPHYSICAL_INCAR_TAGS},
        "kpoints": parsed["kpoints"], "vacancy_count": len(metadata["analysis_vacancies_fractional"]),
    })


def _inspect_sample(sample, root, study):
    from .physics_descriptors import describe_structure

    sample = _object(sample, "sample")
    labels = {key: _text(sample.get(key), f"sample {key}") for key in ("id", "group", "split")}
    if labels["split"] not in {"train", "holdout"}:
        raise ValueError("sample split must be train or holdout")
    stage = study["geometry_stage"]
    metadata = _structure_metadata(sample, stage)
    protocol = deepcopy(_object(sample.get("protocol", {}), "sample protocol"))
    records, texts = _read_artifacts(sample.get("artifacts", {}), root)
    parsed = _parsed_artifacts(records, texts, sample.get("energy_table_row"))
    energies, energy_sources, issues = _energies(parsed, parsed.get("energy_table", {}))
    outcar = parsed.get("outcar", {"termination_status": records["outcar"]["status"]} if "outcar" in records else {})
    oszicar = parsed.get("oszicar", {})
    incar = parsed.get("incar", {})
    outcar_settings = outcar.get("effective_incar", {})
    for key in sorted(incar.keys() & outcar_settings.keys()):
        if incar[key] != outcar_settings[key]:
            issues.append(f"effective_incar_conflict:{key}")
    effective_incar = {**incar, **outcar_settings}
    atom_count = len(parsed.get("contcar", parsed.get("poscar", {})).get("sites", []))
    convergence = assess_convergence(effective_incar, oszicar, outcar, atom_count)
    geometry = parsed.get("poscar" if stage == "initial" else "contcar")
    parent_cell, parent_metric = _inferred_parent(parsed.get("poscar"), metadata.get("supercell_matrix"))
    vacancies = metadata.get("analysis_vacancies_fractional")
    valid_vacancy_count = isinstance(vacancies, list) and len(vacancies) >= 2
    signature = _comparison_signature(protocol, metadata, {**parsed, "incar": effective_incar}, geometry) if (
        valid_vacancy_count and "incar" in parsed
    ) else None
    comparison = json_digest({"protocol_sha256": signature, "parent_metric_angstrom2": parent_metric}) if (
        signature and parent_metric is not None
    ) else None
    if "poscar" in parsed and "contcar" in parsed and [site["element"] for site in parsed["poscar"]["sites"]] != [
        site["element"] for site in parsed["contcar"]["sites"]
    ]:
        issues.append("initial_and_relaxed_atom_order_conflict")
    if any(records[role]["status"] in {"hash_mismatch", "invalid_format", "invalid_encoding", "unreadable"}
           for role in records if not role.startswith("wannier_")):
        issues.append("invalid_primary_artifact")
    for role, record in records.items():
        if record["status"] == "missing" and not role.startswith("wannier_"):
            issues.append(f"declared_artifact_missing:{role}")
    if "outcar" in parsed:
        if not outcar["end_of_run"]:
            issues.append("outcar_end_of_run_unverified")
        elif not energy_sources["outcar"].keys() & energy_sources["oszicar"].keys():
            issues.append("outcar_and_oszicar_energy_match_unavailable")
    if not geometry:
        issues.append(f"missing_geometry:{stage}")
    if not valid_vacancy_count:
        issues.append(f"missing_vacancy_pair:{stage}")
    structure = {**geometry, "vacancies_fractional": vacancies} if geometry and valid_vacancy_count else None
    descriptor_error = None
    if structure is not None:
        try:
            describe_structure(structure, study.get("descriptor_settings", {}))
        except ValueError as error:
            descriptor_error = str(error)
            issues.append("unavailable_geometry_descriptors")
    if parent_metric is None:
        issues.append("inferred_parent_lattice_unavailable")
    if not metadata.get("equivalence_id") or not signature:
        issues.append("incomplete_comparison_metadata")
    if study["energy_kind"] not in energies:
        issues.append("unavailable_target_energy")
    if (convergence["electronic"] != "pass" or convergence["ionic"] not in {"not_applicable", "pass"}
            or (outcar and not outcar.get("end_of_run"))):
        issues.append("convergence_not_established")
    moments = outcar.get("magnetic_moments_mu_b", {})
    moments_status = "observed" if moments else "missing"
    if moments and (not atom_count or any(len(values) != atom_count for values in moments.values())):
        moments, moments_status = {}, "invalid_site_count"
    wannier = _check_wannier(texts["wannier_hr"]) if "wannier_hr" in texts else {
        "status": records.get("wannier_hr", {}).get("status", "missing"),
    }
    if "wannier_hr" in texts:
        records["wannier_hr"]["status"] = "parsed" if wannier["status"] == "pass" else wannier["status"]
    last_step = oszicar["steps"][-1] if oszicar.get("steps") else {}
    observations = {
        "energies_ev": energies, "energy_sources_ev": energy_sources,
        "initial_structure": parsed.get("poscar"), "relaxed_structure": parsed.get("contcar"),
        "inferred_parent_cell_angstrom": parent_cell, "inferred_parent_metric_angstrom2": parent_metric,
        "incar": incar, "outcar_effective_incar": outcar_settings,
        "kpoints": parsed.get("kpoints"), "convergence": convergence, "descriptor_error": descriptor_error,
        "magnetic_moments_mu_b": moments, "magnetic_moments_status": moments_status,
        "total_magnetic_moment_mu_b": last_step.get("total_moment_mu_b"), "wannier_hr": wannier,
    }
    values = {**labels, "artifacts": records, "structure_metadata": metadata, "protocol": protocol,
              "observations": observations, "protocol_sha256": signature, "comparison_sha256": comparison, "issues": issues,
              "status": "excluded" if issues else "qualified"}
    dataset_row = None
    if not issues:
        dataset_row = {**labels, "energy_ev": energies[study["energy_kind"]],
                       "structure": structure, "feature_phase": stage, "configuration_orbit": metadata["equivalence_id"],
                       "provenance": {"protocol_sha256": signature, "comparison_sha256": comparison,
                                      "inferred_parent_metric_angstrom2": parent_metric, "artifacts": records,
                                      "geometry_stage": stage, "energy_kind": study["energy_kind"], "energy_unit": "eV/cell",
                                      "structure_metadata": metadata},
                       }
    return values, dataset_row


def import_materials(manifest: dict, root: Path) -> dict:
    """Audit a local manifest and prepare a same-protocol total-energy dataset."""
    from .physics_discovery import partitions

    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("The local data root must be a directory")
    manifest = _object(manifest, "manifest")
    if type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1:
        raise ValueError("Unknown materials manifest schema_version")
    source = deepcopy(_object(manifest.get("source"), "source"))
    for field in ("id", "revision", "classification"):
        _text(source.get(field), f"source {field}")
    if source["classification"] not in {"synthetic", "real", "unverified"}:
        raise ValueError("source classification must be synthetic, real, or unverified")
    study = deepcopy(_object(manifest.get("study"), "study"))
    _text(study.get("target_reference"), "study target_reference")
    if study.get("energy_kind") not in ENERGY_KINDS or study.get("geometry_stage") not in ("initial", "relaxed"):
        raise ValueError("Specify a supported energy kind and initial or relaxed geometry_stage")
    rows = manifest.get("samples")
    if not isinstance(rows, list) or not rows:
        raise ValueError("samples must be a nonempty array")
    inspected = [_inspect_sample(row, root, study) for row in rows]
    samples = [sample for sample, _ in inspected]
    if len({sample["id"] for sample in samples}) != len(samples):
        raise ValueError("Duplicate sample ID in materials manifest")
    accepted = [row for _, row in inspected if row is not None]
    issues = []
    if len({row["provenance"]["protocol_sha256"] for row in accepted}) > 1:
        issues.append("incompatible_source_protocols")
    elif accepted and not _consistent_parent_metrics(accepted):
        issues.append("inconsistent_inferred_parent_lattices")
    orbits = {split: {row["configuration_orbit"] for row in accepted if row["split"] == split}
              for split in ("train", "holdout")}
    if orbits["train"] & orbits["holdout"]:
        issues.append("equivalent_configurations_cross_split")
    partition_error = None
    try:
        partitions(accepted)
    except ValueError as error:
        issues.append("invalid_discovery_partitions")
        partition_error = str(error)
    digest = json_digest(manifest)
    dataset = None if issues else {
        "target_reference": study["target_reference"], "descriptor_settings": study.get("descriptor_settings", {}),
        "feature_phase": study["geometry_stage"], "samples": accepted,
        "provenance": {"source": source, "manifest_sha256": digest},
    }
    return {"schema_version": 1, "status": "dataset_blocked" if issues else "dataset_ready",
            "source": source, "study": study, "manifest_sha256": digest, "samples": samples,
            "issues": issues, "partition_error": partition_error, "dataset": dataset}
