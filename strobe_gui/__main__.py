"""Launch via python3 -m strobe_gui [--demo]."""
import argparse
import sys

def main():
    p = argparse.ArgumentParser(description='Strobe monitor')
    p.add_argument('--e42', '--e43', '--e44', dest='e42', action='store_true', help='Binary monitor; E43 supports explicit reduction and DISARM')
    p.add_argument('--demo', action='store_true', help='PC-only simulated data; no USB access')
    p.add_argument('--port', default='/dev/ttyACM0')
    p.add_argument('--check', action='store_true', help='check GUI dependencies without opening a device')
    args = p.parse_args()
    try:
        from PyQt6.QtWidgets import QApplication
        if args.e42:
            from .e42_gui import MainWindow
        else:
            from .gui import MainWindow
    except ImportError as e:
        print(f'GUI import failed: {e}', file=sys.stderr)
        return 1
    if args.demo and args.e42:
        p.error('--demo is available in the legacy GUI only; use an E42 JSON report for offline viewing')
    if args.check:
        print('PyQt6 and Matplotlib QtAgg imports succeeded')
        return 0
    app = QApplication(sys.argv[:1])
    window = MainWindow(args.port)
    window.show()
    if args.demo:
        window.start_demo()
    return app.exec()

if __name__ == '__main__':
    raise SystemExit(main())
