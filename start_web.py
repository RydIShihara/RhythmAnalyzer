import argparse
import webbrowser
import multiprocessing
from rhythm_parser.workbench.web import Workbench

def main():
    parser = argparse.ArgumentParser(description='节奏解析本地工作台')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    server = Workbench(('127.0.0.1', args.port))
    url = f'http://127.0.0.1:{server.server_port}'
    print(f'节奏解析工作台: {url}', flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.cancel_jobs()
        server.server_close()

if __name__ == '__main__':
    multiprocessing.freeze_support()
    main()
