import argparse

from atowm_remote.server import serve


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve one SSH workspace request on stdin.")
    parser.parse_args()
    serve()


if __name__ == "__main__":
    main()
