import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="View or start a remote desktop application.")
    parser.add_argument("uri")
    parser.add_argument("session")
    parser.add_argument("name")
    parser.add_argument("desktop", nargs="?")
    args = parser.parse_args()

    from atowm_viewer.viewer import view

    view(args.uri, args.session, args.name, args.desktop)


if __name__ == "__main__":
    main()
