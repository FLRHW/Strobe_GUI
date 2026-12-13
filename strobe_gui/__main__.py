"""Launch via python3 -m strobe_gui [--demo]."""
import argparse
import sys

def main():
    p = argparse.ArgumentParser(description='Read-only Strobe monitor')
    p.add_argument('--demo', action='store_true', help='PC-only simulated data; no USB access')
    p.add_argument('--port', default='/dev/ttyACM0')
    p.add_argument('--check', action='store_true', help='check GUI dependencies without opening a device')
    args = p.parse_args()
    try:
        from PyQt6.QtWidgets import QApplication
        from .gui import MainWindow
    except ImportError as e:
        print(f'GUI import failed: {e}', file=sys.stderr)
        return 1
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
