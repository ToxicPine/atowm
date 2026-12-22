from atowm_common.cli import Parser
from atowm_common.diagnostics import log_json

from atowm_remote.server import serve


def main() -> None:
    parser = Parser(description="Serve one SSH workspace request on stdin.")
    parser.parse_args()
    log_json()
    serve()


if __name__ == "__main__":
    main()
