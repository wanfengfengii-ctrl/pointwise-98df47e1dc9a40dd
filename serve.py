import argparse
from pathlib import Path
from threading import Thread

from air.service import build_air_server
from program.director import DirectorHandler, build_director_server


class ReadyDirectorHandler(DirectorHandler):
    def route(self, db, method, parts, payload):
        if method == "GET" and parts == ("health",):
            return 200, {"status": "ready", "air_url": self.server.air_url}
        return super().route(db, method, parts, payload)


def run_services(state_dir, host, port):
    director_url = f"http://{host}:{port}"
    with build_air_server(state_dir / "air.sqlite", director_url) as air:
        air_url = f"http://{host}:{air.server_port}"
        with build_director_server(state_dir / "director.sqlite", air_url, port) as director:
            director.air_url = air_url
            director.RequestHandlerClass = ReadyDirectorHandler
            air_thread = Thread(target=air.serve_forever, name="air-service")
            air_thread.start()
            try:
                director.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                air.shutdown()
                air_thread.join()


def main():
    parser = argparse.ArgumentParser(description="Run the director and air HTTP services")
    parser.add_argument("--host", required=True, choices=("127.0.0.1",))
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--state-dir", type=Path, default=Path(".radio-state"))
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    args.state_dir.mkdir(parents=True, exist_ok=True)
    run_services(args.state_dir, args.host, args.port)


if __name__ == "__main__":
    main()
