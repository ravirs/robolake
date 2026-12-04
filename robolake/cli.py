import argparse
import json
import sys
from pathlib import Path

from .aloha import import_aloha
from .catalog import DATASETS, Catalog, CatalogError
from .demo import load_demo, repair_demo
from .diff import compare, render
from .pages import build_pages
from .server import serve


def print_version(version: dict) -> None:
    print(f"Dataset {version['dataset']} published as {version['id']}")
    print(f"{len(version['episodes'])} validated · {len(version['quarantined'])} quarantined")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="robolake", description="Ingest and explore local robot data.")
    parser.add_argument("--root", type=Path, default=Path(".robolake"), help="Local catalog and asset directory")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Load and publish the bundled synthetic sample")
    demo.add_argument("--repair", action="store_true", help="Publish a corrected revision of the timing fault")
    demo.add_argument("--serve", action="store_true", help="Open a local HTTP server after loading")
    demo.add_argument("--port", type=int, default=8765, help="Viewer port when using --serve")
    aloha = commands.add_parser("import-aloha", help="Fetch and validate episodes from the pinned LeRobot dataset")
    aloha.add_argument("--episodes", type=int, choices=range(1, 51), default=3, metavar="1-50")
    viewer = commands.add_parser("serve", help="Serve the local episode explorer")
    viewer.add_argument("--host", default="127.0.0.1")
    viewer.add_argument("--port", type=int, default=8765)
    commands.add_parser("catalog", help="List local datasets and versions")
    publish = commands.add_parser("publish", help="Publish or replay a dataset snapshot")
    publish.add_argument("dataset", choices=DATASETS)
    revalidate = commands.add_parser("revalidate", help="Apply the current validation rules to a dataset")
    revalidate.add_argument("dataset", choices=DATASETS)
    manifest = commands.add_parser("manifest", help="Print a pinned dataset manifest")
    manifest.add_argument("version")
    diff = commands.add_parser("diff", help="Show how one dataset version differs from another")
    diff.add_argument("old", metavar="OLD_VERSION")
    diff.add_argument("new", metavar="NEW_VERSION")
    diff.add_argument("--json", action="store_true", help="Print the comparison as JSON")
    verify = commands.add_parser("verify", help="Check the checksums of a dataset version and its assets")
    verify.add_argument("version")
    pages = commands.add_parser("export-pages", help="Build the static synthetic demo for GitHub Pages")
    pages.add_argument("--output", type=Path, default=Path("docs"))
    pages.add_argument("--repository", metavar="OWNER/NAME", help="GitHub repository shown in the site navigation")
    args = parser.parse_args(argv)

    try:
        if args.command == "export-pages":
            build_pages(args.output, args.repository)
            print(f"GitHub Pages demo built in {args.output}")
            return 0
        catalog = Catalog(args.root)
        match args.command:
            case "demo":
                print_version(load_demo(catalog))
                if args.repair:
                    print_version(repair_demo(catalog))
                if args.serve:
                    serve(catalog, "127.0.0.1", args.port)
            case "import-aloha":
                version = import_aloha(catalog, args.episodes, lambda msg: print(msg, file=sys.stderr))
                print_version(version)
            case "serve":
                serve(catalog, args.host, args.port)
            case "catalog":
                print(json.dumps(catalog.index(), indent=2))
            case "publish":
                print_version(catalog.publish(args.dataset))
            case "revalidate":
                counts = catalog.revalidate(args.dataset)
                print(f"Rules v{counts['rules_version']}: {counts['validated']} validated · "
                      f"{counts['quarantined']} quarantined recordings in {args.dataset}")
            case "manifest":
                print(json.dumps(catalog.version(args.version), indent=2))
            case "diff":
                comparison = compare(catalog, args.old, args.new)
                print(json.dumps(comparison, indent=2, ensure_ascii=False) if args.json else render(comparison))
            case "verify":
                print(f"Verified {catalog.verify(args.version)} objects for version {args.version}")
    except (CatalogError, OSError, ValueError) as exc:
        print(f"RoboLake: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
