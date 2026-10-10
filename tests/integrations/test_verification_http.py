"""Connection permits survive handler failures and thread-start failures."""
import threading,unittest
from unittest.mock import Mock,patch
from http.server import ThreadingHTTPServer
from genshin_assistant.common.verification_http import BoundedHTTPServer

class PermitTests(unittest.TestCase):
    def server(self):
        server=BoundedHTTPServer.__new__(BoundedHTTPServer)
        server.connection_slots=threading.BoundedSemaphore(1)
        server.shutdown_request=Mock()
        return server
    def test_rejected_connection_is_closed_without_starting_a_thread(self):
        server=self.server();server.connection_slots.acquire()
        with patch.object(ThreadingHTTPServer,'process_request') as start:
            server.process_request('socket','address');start.assert_not_called()
        server.shutdown_request.assert_called_once_with('socket')
    def test_thread_start_failure_releases_permit(self):
        server=self.server()
        with patch.object(ThreadingHTTPServer,'process_request',side_effect=RuntimeError('thread start failed')):
            with self.assertRaises(RuntimeError):server.process_request('socket','address')
        self.assertTrue(server.connection_slots.acquire(False))
        self.assertFalse(server.connection_slots.acquire(False))
    def test_handler_failure_releases_permit(self):
        server=self.server();server.connection_slots.acquire()
        with patch.object(ThreadingHTTPServer,'process_request_thread',side_effect=RuntimeError('handler failed')):
            with self.assertRaises(RuntimeError):server.process_request_thread('socket','address')
        self.assertTrue(server.connection_slots.acquire(False))
        self.assertFalse(server.connection_slots.acquire(False))

if __name__=='__main__':unittest.main()
