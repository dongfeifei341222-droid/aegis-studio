from pathlib import Path
import threading
from urllib.request import urlopen
from urllib.error import HTTPError
import pytest
from scripts.serve_frontend import create_server


def test_desktop_injects_owned_api_and_does_not_expose_configuration(tmp_path):
    (tmp_path/'index.html').write_text("const API='http://127.0.0.1:8000';",encoding='utf-8')
    (tmp_path/'.env').write_text('test-only-private',encoding='utf-8')
    server=create_server(port=0,root=tmp_path,api_url='http://127.0.0.1:12345')
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        origin=f'http://127.0.0.1:{server.server_port}'
        with urlopen(origin+'/index.html') as response:
            assert response.read() == b"const API='http://127.0.0.1:12345';"
        with pytest.raises(HTTPError) as error:
            urlopen(origin+'/.env')
        assert error.value.code==404
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize('url',["http://evil.example","http://127.0.0.1:1234';alert(1);//"])
def test_injected_url_is_bounded_to_loopback(tmp_path,url):
    (tmp_path/'index.html').write_text('',encoding='utf-8')
    with pytest.raises(ValueError):
        create_server(port=0,root=tmp_path,api_url=url)
