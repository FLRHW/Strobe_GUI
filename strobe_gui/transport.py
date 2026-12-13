"""Linux USB CDC without pySerial. Only the documented read-only commands."""
import os
import termios
from .protocol import COMMANDS, LineDecoder

class SerialTransport:
    def __init__(self, path):
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        self.decoder = LineDecoder()
        self.tx = bytearray()
        try:
            a = termios.tcgetattr(self.fd)
            a[0] = a[1] = a[3] = 0
            a[2] = termios.CLOCAL | termios.CREAD | termios.CS8
            a[4] = a[5] = termios.B115200
            a[6][termios.VMIN] = 0
            a[6][termios.VTIME] = 0
            termios.tcsetattr(self.fd, termios.TCSANOW, a)
            termios.tcflush(self.fd, termios.TCIOFLUSH)
        except BaseException:
            self.close()
            raise

    def send(self, command):
        if command not in COMMANDS:
            raise ValueError('unsupported command')
        data = (command + '\n').encode('ascii')
        if len(self.tx) + len(data) > 512:
            raise OSError('serial command queue full')
        self.tx.extend(data)

    def poll(self):
        if self.fd is None:
            return []
        if self.tx:
            try:
                n = os.write(self.fd, self.tx)
                del self.tx[:n]
            except BlockingIOError:
                pass
        records = []
        for _ in range(8):  # bounded per GUI tick
            try:
                data = os.read(self.fd, 4096)
            except BlockingIOError:
                break
            if not data:
                break
            records.extend(self.decoder.feed(data))
        return records

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
