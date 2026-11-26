import socket
import urllib.request

import pytest
from conftest import NetworkBlocked


def test_real_sockets_are_blocked():
    with pytest.raises(NetworkBlocked):
        socket.create_connection(("192.0.2.1", 443), timeout=1)
    s = socket.socket()
    try:
        with pytest.raises(NetworkBlocked):
            s.connect(("192.0.2.1", 443))
    finally:
        s.close()
    with pytest.raises((NetworkBlocked, OSError)):
        urllib.request.urlopen("https://oauth2.googleapis.com/tokeninfo", timeout=1)
