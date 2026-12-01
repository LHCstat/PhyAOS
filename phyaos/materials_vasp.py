"""Extract the VASP evidence used by the local materials importer."""

from io import StringIO
import math
import re


NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?"
SCF_ROW = re.compile(rf"\s*[A-Za-z][\w-]*:\s+(\d+)\s+{NUMBER}\s+({NUMBER})\s+({NUMBER})(?:\s|$)")
SCF_PREFIX = re.compile(r"\s*[A-Za-z][\w-]*:\s+\d+\b")
IONIC_ROW = re.compile(rf"\s*(\d+)\s+F\s*=\s*({NUMBER})\s+E0\s*=\s*({NUMBER})(?:\s|$)")
IONIC_PREFIX = re.compile(r"\s*\d+\s+F\s*=")
TOTEN = re.compile(rf"^\s*free\s+energy\s+TOTEN\s*=\s*({NUMBER})\s+eV", re.MULTILINE)
EXTRAPOLATED = re.compile(rf"^\s*energy\s+without\s+entropy\s*=\s*({NUMBER})\s+energy\(sigma->0\)\s*=\s*({NUMBER})", re.MULTILINE)
MAGNETIZATION = re.compile(r"\s*magnetization\s+\(([xyz])\)\s*")
EFFECTIVE_INCAR = re.compile(
    rf"^\s*(NSW|EDIFFG?|IBRION|ENCUT|ISMEAR|SIGMA|ISPIN|NELECT)\s*=\s*({NUMBER})(?:\s|;|$)", re.MULTILINE,
)
FORCE_HEADER = re.compile(r"\s*POSITION\s+TOTAL-FORCE\s+\(eV/Angst\)")
OUTCAR_HEADER = re.compile(r"^[ \t]*vasp\.\d+\.\d+\b", re.IGNORECASE | re.MULTILINE)
OUTCAR_FOOTER = re.compile(
    r"^[ \t]*general timing and accounting informations? for this job[ \t]*:[ \t]*\r?$",
    re.IGNORECASE | re.MULTILINE,
)
ACCOUNTING_ROW = re.compile(
    r"\s*(?:(?:total cpu time used|user time|system time|elapsed time)\s*\(sec\)|"
    r"(?:maximum|average) memory used\s*\(kb\)|(?:minor|major) page faults|"
    r"(?:in)?voluntary context switches)\s*:\s*\S+\s*", re.IGNORECASE,
)
IONIC_STOP = "reached required accuracy - stopping structural energy minimisation"


def vasp_float(value: str) -> float:
    result = float(value.replace("D", "E").replace("d", "e"))
    if not math.isfinite(result):
        raise ValueError("VASP numbers must be finite")
    return result


def parse_structure(text: str) -> dict:
    from ase.io import read
    from numpy.linalg import LinAlgError

    # Passing an in-memory stream prevents ASE from reading unlisted sidecars.
    try:
        atoms = read(StringIO(text), format="vasp")
        fractional = atoms.get_scaled_positions(wrap=False).tolist()
    except (AttributeError, AssertionError, IndexError, KeyError, LinAlgError, RuntimeError, ValueError) as error:
        raise ValueError("Invalid VASP structure or missing explicit element symbols") from error
    if not atoms or atoms.cell.rank != 3:
        raise ValueError("VASP structure must have atoms and a three-dimensional cell")
    cell = atoms.cell.array.tolist()
    if not all(math.isfinite(value) for row in cell + fractional for value in row):
        raise ValueError("VASP structure contains nonfinite geometry")
    return {"cell_angstrom": cell, "sites": [
        {"element": element, "fractional": position}
        for element, position in zip(atoms.get_chemical_symbols(), fractional, strict=True)
    ]}


def parse_incar(text: str) -> dict[str, str]:
    settings = {}
    for line in text.splitlines():
        for item in re.split(";", re.split(r"[!#]", line, maxsplit=1)[0]):
            if not item.strip():
                continue
            key, separator, value = item.partition("=")
            key = key.strip().upper()
            if not separator or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or not value.strip() or key in settings:
                raise ValueError("Unsupported or duplicate INCAR assignment")
            tokens = value.split()
            settings[key] = " ".join(
                format(vasp_float(token), ".17g") if re.fullmatch(NUMBER, token) else token.upper()
                for token in tokens
            )
    if not settings:
        raise ValueError("Empty INCAR")
    return settings


def parse_kpoints(text: str) -> list[str]:
    lines = [" ".join(re.split(r"[!#]", line, maxsplit=1)[0].upper().split()) for line in text.splitlines()[1:]]
    lines = [line for line in lines if line]
    if len(lines) < 3:
        raise ValueError("Truncated KPOINTS")
    count = int(lines[0])
    if count < 0 or lines[1].startswith("L"):
        raise ValueError("Unsupported KPOINTS mode for total-energy comparison")
    if count == 0 and lines[1].startswith(("G", "M")):
        mesh = [int(value) for value in lines[2].split()]
        if len(mesh) != 3 or any(value < 1 for value in mesh) or len(lines) > 4:
            raise ValueError("Invalid KPOINTS mesh")
        shift = [vasp_float(value) for value in lines[3].split()] if len(lines) == 4 else [0.0] * 3
        if len(shift) != 3:
            raise ValueError("Invalid KPOINTS mesh shift")
        return ["0", lines[1][0], " ".join(map(str, mesh)), " ".join(map(str, shift))]
    if count < 1 or lines[1][0] not in "CRK" or len(lines) != count + 2:
        raise ValueError("Unsupported KPOINTS mode or incomplete explicit points")
    if any(len(line.split()) != 4 for line in lines[2:]):
        raise ValueError("Explicit KPOINTS require three coordinates and a weight")
    return [str(count), lines[1][0], *[" ".join(str(vasp_float(value)) for value in line.split()) for line in lines[2:]]]


def parse_oszicar(text: str) -> dict:
    steps = []
    pending = 0
    last_deltas = None
    valid_sequence = True
    for line in text.splitlines():
        if match := SCF_ROW.match(line):
            pending += 1
            valid_sequence &= int(match[1]) == pending
            last_deltas = (match[2], match[3])
        elif SCF_PREFIX.match(line):
            valid_sequence = False
        elif match := IONIC_ROW.match(line):
            valid_sequence &= int(match[1]) == len(steps) + 1 and bool(pending)
            total = re.search(rf"\bmag\s*=\s*({NUMBER})(?:\s|$)", line)
            try:
                deltas = tuple(vasp_float(value) for value in last_deltas) if last_deltas else None
            except ValueError:
                deltas = None
            steps.append({"free": vasp_float(match[2]), "sigma_zero": vasp_float(match[3]),
                          "scf_deltas_ev": deltas,
                          "total_moment_mu_b": vasp_float(total[1]) if total else None})
            pending, last_deltas = 0, None
        elif IONIC_PREFIX.match(line):
            valid_sequence = False
    return {"steps": steps, "complete_steps_only": bool(steps) and valid_sequence and not pending}


def _single_outcar_run(text):
    footers = list(OUTCAR_FOOTER.finditer(text))
    if len(footers) > 1 or len(OUTCAR_HEADER.findall(text)) > 1:
        return "", "multiple_runs"
    if not footers:
        return text, "missing_footer"
    footer = footers[0]
    accounting = [line.strip() for line in text[footer.end():].splitlines() if line.strip()]
    if any(set(line) != {"="} and not ACCOUNTING_ROW.fullmatch(line) for line in accounting):
        return "", "unexpected_output_after_footer"
    return text[:footer.start()], "complete"


def parse_outcar(text: str) -> dict:
    text, termination = _single_outcar_run(text)
    energy_records = list(EXTRAPOLATED.finditer(text))
    energies = {}
    prior_end = energy_records[-2].end() if len(energy_records) > 1 else 0
    if energy_records:
        energy = energy_records[-1]
        total = list(TOTEN.finditer(text, prior_end, energy.start()))
        energies = {"without_entropy": vasp_float(energy[1]), "sigma_zero": vasp_float(energy[2])}
        if total:
            energies["free"] = vasp_float(total[-1][1])
    magnetic = {}
    moment_axis = None
    moment_rows = []
    force_rows = None
    final_force_norms = []
    for line in text[prior_end:].splitlines():
        if FORCE_HEADER.match(line):
            final_force_norms = []
            force_rows = []
        elif force_rows is not None:
            fields = line.split()
            if len(fields) == 1 and set(fields[0]) == {"-"}:
                if force_rows:
                    final_force_norms = force_rows
                    force_rows = None
            elif len(fields) == 6 and all(re.fullmatch(NUMBER, field) for field in fields):
                force_rows.append(math.hypot(*(vasp_float(value) for value in fields[3:])))
            else:
                force_rows = None
        if match := MAGNETIZATION.fullmatch(line):
            moment_axis = match[1]
            magnetic.pop(moment_axis, None)
            moment_rows = []
        elif moment_axis:
            fields = line.split()
            if fields and fields[0].isdigit() and len(fields) >= 2:
                if int(fields[0]) == len(moment_rows) + 1:
                    moment_rows.append(vasp_float(fields[-1]))
                else:
                    moment_axis = None
            elif fields and fields[0] == "tot":
                if moment_rows:
                    magnetic[moment_axis] = moment_rows
                moment_axis = None
    lowercase = text.lower()
    return {"energies_ev": energies, "magnetic_moments_mu_b": magnetic,
            "force_norms_ev_per_angstrom": final_force_norms,
            "effective_incar": {match[1]: format(vasp_float(match[2]), ".17g") for match in EFFECTIVE_INCAR.finditer(text)},
            "end_of_run": termination == "complete", "termination_status": termination,
            "ionic_stop_observed": IONIC_STOP in lowercase}


def assess_convergence(incar: dict, oszicar: dict, outcar: dict, atom_count: int) -> dict:
    steps = oszicar.get("steps", [])
    result = {"electronic": "unknown", "ionic": "unknown", "ionic_steps_observed": len(steps),
              "outcar_end_of_run": outcar.get("end_of_run", False),
              "outcar_termination_status": outcar.get("termination_status", "unavailable"),
              "completion_evidence": "outcar_footer" if outcar.get("end_of_run") else None}
    try:
        nsw = int(incar["NSW"])
        ediff = vasp_float(incar["EDIFF"])
    except (KeyError, ValueError):
        return result
    if nsw < 0 or ediff <= 0:
        return result
    ibrion = incar.get("IBRION")
    static = ibrion == "-1" or (nsw == 0 and ibrion in {None, "1", "2", "3"})
    if static:
        result["ionic"] = "not_applicable"
    if not oszicar.get("complete_steps_only") or (static and len(steps) != 1):
        return result
    if static and not outcar:
        result["completion_evidence"] = "static_oszicar_summary"
    if any(step["scf_deltas_ev"] is None for step in steps):
        return result
    result["electronic"] = "pass" if all(
        all(abs(delta) < ediff for delta in step["scf_deltas_ev"]) for step in steps
    ) else "fail"
    if static or ibrion not in {"1", "2", "3"} or not outcar.get("end_of_run") or "EDIFFG" not in incar:
        return result
    if len(steps) > nsw:
        result["ionic"] = "fail"
        return result
    threshold = vasp_float(incar["EDIFFG"])
    forces = outcar.get("force_norms_ev_per_angstrom", [])
    if threshold < 0 and atom_count and len(forces) == atom_count:
        observed = max(forces)
        if not math.isfinite(observed):
            result["ionic"] = "fail"
            return result
        result["max_force_ev_per_angstrom"] = observed
    elif threshold > 0 and len(steps) >= 2:
        observed = abs(steps[-1]["free"] - steps[-2]["free"])
        if not math.isfinite(observed):
            result["ionic"] = "fail"
            return result
        result["last_ionic_energy_change_ev"] = observed
    else:
        return result
    if observed >= abs(threshold):
        result["ionic"] = "fail"
    elif outcar.get("ionic_stop_observed"):
        result["ionic"] = "pass"
    return result
