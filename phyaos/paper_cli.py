"""Local provenance, extraction and quantitative assessment commands."""

from pathlib import Path

from .experiment_runner import load_json


def add_paper_commands(commands):
    paper = commands.add_parser("paper", help="verify paper evidence, extract text and assess results")
    actions = paper.add_subparsers(dest="paper_action", required=True)
    freeze = actions.add_parser("freeze", help="freeze a local paper source manifest")
    verify = actions.add_parser("verify", help="verify a frozen paper source manifest")
    extract = actions.add_parser("extract", help="extract local text from a frozen paper manifest")
    claims = actions.add_parser("freeze-claims", help="bind proposed annotations to verified source spans")
    for action in (freeze, verify, extract, claims):
        action.add_argument("manifest", type=Path)
        action.add_argument("--root", required=True, type=Path)
    for action in (verify, extract):
        action.add_argument("--sha256", help="independently recorded frozen manifest SHA-256")
    claims.add_argument("annotations", type=Path)
    claims.add_argument("--sha256", required=True, help="independently recorded frozen manifest SHA-256")
    rubric = actions.add_parser("freeze-rubric", help="freeze quantitative criteria for a paper")
    rubric.add_argument("rubric", type=Path)
    assess = actions.add_parser("assess", help="score measurements against an independently pinned rubric")
    assess.add_argument("rubric", type=Path)
    assess.add_argument("attempt", type=Path)
    assess.add_argument("--sha256", required=True, help="independently recorded frozen rubric SHA-256")
    assess.add_argument("--evidence-root", type=Path, help="verify local artifacts stored by SHA-256 filename")


def _read_assessment(path):
    return load_json(path.read_text(encoding="utf-8-sig"), unique_keys=True, preserve_decimal=True)


def run_paper_command(args):
    match args.paper_action:
        case "freeze-rubric":
            from .paper_evaluation import freeze_paper_rubric

            return freeze_paper_rubric(_read_assessment(args.rubric))
        case "assess":
            from .paper_evaluation import evaluate_paper_attempt

            return evaluate_paper_attempt(_read_assessment(args.rubric), _read_assessment(args.attempt),
                                          expected_rubric_sha256=args.sha256, evidence_root=args.evidence_root)
    from .paper_intake import freeze_paper_manifest, verify_paper_manifest

    manifest = load_json(args.manifest.read_text(encoding="utf-8-sig"), unique_keys=True)
    match args.paper_action:
        case "freeze":
            return freeze_paper_manifest(manifest, args.root)
        case "verify":
            return verify_paper_manifest(manifest, args.root, expected_sha256=args.sha256)
        case "extract":
            from .paper_text import extract_paper_text

            return extract_paper_text(manifest, args.root, expected_sha256=args.sha256)
        case "freeze-claims":
            from .paper_claims import freeze_paper_claims

            annotations = load_json(args.annotations.read_text(encoding="utf-8-sig"), unique_keys=True)
            return freeze_paper_claims(manifest, args.root, annotations, expected_manifest_sha256=args.sha256)
