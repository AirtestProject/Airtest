# encoding=utf-8
import errno
import socket
import unittest

from airtest.utils.safesocket import SafeSocket


class FakeSocket(object):
    def __init__(self, timeout, responses):
        self.timeout = timeout
        self.responses = list(responses)
        self.recv_timeouts = []

    def gettimeout(self):
        return self.timeout

    def settimeout(self, timeout):
        self.timeout = timeout

    def recv(self, size):
        self.recv_timeouts.append(self.timeout)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class TestSafeSocket(unittest.TestCase):
    def test_timed_receive_restores_timeout_after_success(self):
        for timeout in (None, 0, 5):
            raw = FakeSocket(timeout, [b"ab", b"cd"])
            sock = SafeSocket(raw)
            self.assertEqual(sock.recv_with_timeout(4, 0.25), b"abcd")
            self.assertEqual(raw.recv_timeouts, [0.25, 0.25])
            self.assertEqual(raw.gettimeout(), timeout)

    def test_timed_receive_restores_timeout_after_timeout(self):
        for timeout in (None, 0, 5):
            raw = FakeSocket(timeout, [b"ab", socket.timeout("timed out"), b"cd"])
            sock = SafeSocket(raw)
            self.assertIsNone(sock.recv_with_timeout(4, 0.25))
            self.assertEqual(raw.gettimeout(), timeout)
            self.assertEqual(sock.recv(4), b"abcd")
            self.assertEqual(raw.recv_timeouts, [0.25, 0.25, timeout])

    def test_timed_receive_restores_timeout_after_error(self):
        for response in (b"", socket.error(errno.ECONNRESET, "reset")):
            raw = FakeSocket(5, [response])
            with self.assertRaises(socket.error):
                SafeSocket(raw).recv_with_timeout(1, 0.25)
            self.assertEqual(raw.gettimeout(), 5)

    def test_nonblocking_receive_restores_timeout_after_success(self):
        for timeout in (None, 0, 5):
            raw = FakeSocket(timeout, [b"ab", b"cd"])
            self.assertEqual(SafeSocket(raw).recv_nonblocking(4), b"abcd")
            self.assertEqual(raw.recv_timeouts, [0, 0])
            self.assertEqual(raw.gettimeout(), timeout)

    def test_nonblocking_receive_preserves_partial_data(self):
        for code in (errno.EAGAIN, errno.EWOULDBLOCK, 10035):
            raw = FakeSocket(5, [b"ab", socket.error(code, "would block"), b"cd"])
            sock = SafeSocket(raw)
            self.assertIsNone(sock.recv_nonblocking(4))
            self.assertEqual(raw.gettimeout(), 5)
            self.assertEqual(sock.recv(4), b"abcd")
            self.assertEqual(raw.recv_timeouts, [0, 0, 5])

    def test_nonblocking_receive_propagates_connection_errors(self):
        for code in (errno.ECONNRESET, errno.ECONNABORTED, 10053, 10054):
            error = socket.error(code, "connection failed")
            raw = FakeSocket(5, [error])
            with self.assertRaises(socket.error) as raised:
                SafeSocket(raw).recv_nonblocking(1)
            self.assertIs(raised.exception, error)
            self.assertEqual(raw.gettimeout(), 5)

    def test_nonblocking_receive_propagates_eof(self):
        raw = FakeSocket(5, [b""])
        with self.assertRaises(socket.error):
            SafeSocket(raw).recv_nonblocking(1)
        self.assertEqual(raw.gettimeout(), 5)

    def test_buffered_receive_restores_timeout(self):
        for method in ("recv_with_timeout", "recv_nonblocking"):
            raw = FakeSocket(5, [])
            sock = SafeSocket(raw)
            sock.buf = b"abcd"
            self.assertEqual(getattr(sock, method)(2), b"ab")
            self.assertEqual(sock.buf, b"cd")
            self.assertEqual(raw.recv_timeouts, [])
            self.assertEqual(raw.gettimeout(), 5)


class TestSafeSocketConnection(unittest.TestCase):
    def setUp(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(2)
        self.client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(self.client.close)
        self.client.settimeout(2)
        self.client.connect(listener.getsockname())
        self.peer, _ = listener.accept()
        self.addCleanup(self.peer.close)
        self.peer.settimeout(2)
        self.sock = SafeSocket(self.client)

    def test_timed_receive_keeps_timeout_and_partial_data(self):
        self.peer.sendall(b"ab")
        self.assertIsNone(self.sock.recv_with_timeout(4, 0.01))
        self.assertEqual(self.client.gettimeout(), 2)
        self.peer.sendall(b"cd")
        self.assertEqual(self.sock.recv(4), b"abcd")

    def test_empty_nonblocking_poll_preserves_connection_mode(self):
        self.assertIsNone(self.sock.recv_nonblocking(4))
        self.assertEqual(self.client.gettimeout(), 2)
        self.peer.sendall(b"data")
        self.assertEqual(self.sock.recv(4), b"data")

    def test_peer_close_still_raises(self):
        self.peer.close()
        with self.assertRaises(socket.error):
            self.sock.recv_with_timeout(1, 0.25)
        self.assertEqual(self.client.gettimeout(), 2)


if __name__ == "__main__":
    unittest.main()
