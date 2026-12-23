"""Validate loopback-only pages, installer allowlist, manifest and shutdown controls."""
import hashlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from struct import unpack
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

import app
import distribution


class DistributionTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.packages=self.root/"packages"
        self.packages.mkdir()
        self.enterContext(patch.object(distribution,"PACKAGES",self.packages))
        self.server=self.enterContext(app.LocalServer(("127.0.0.1",0),app.Handler))
        self.port=self.server.server_port
        self.thread=Thread(target=self.server.serve_forever,args=(.015,),daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join,1)
        self.addCleanup(self.server.shutdown)

    def request(self,path,headers=None,body=None,status=200):
        conn=HTTPConnection("127.0.0.1",self.port,timeout=4)
        try:
            conn.request("POST" if body else "GET",path,body=body,headers=headers or {})
            response=conn.getresponse()
            self.assertEqual(response.status,status,path)
            return response.headers,response.read()
        finally:
            conn.close()

    def test_reopening_uses_the_running_server(self):
        with self.assertRaises(OSError):
            with app.LocalServer(("127.0.0.1",self.port),app.Handler):
                self.fail("two services bound to the same address")
        with patch("sys.argv",["app.py","--install-page","--port",str(self.port)]), \
                patch.object(app.webbrowser,"open") as launch,patch.object(app,"initialize") as init:
            app.serve()
            init.assert_not_called()
            launch.assert_called_once_with(f"http://127.0.0.1:{self.port}/install")

    def test_loopback_and_manifest(self):
        for path in ("/","/install","/sw.js","/app.webmanifest"):
            self.request(path,{"Host":"example.invalid"},status=403)
            headers,data=self.request(path)
            self.assertEqual(headers["Cross-Origin-Resource-Policy"],"same-origin")
            self.assertNotIn(b"{{",data)
        self.assertEqual(headers.get_content_type(),"application/manifest+json")
        manifest=json.loads(data)
        self.assertEqual((manifest["scope"],manifest["start_url"],manifest["display"]),("/","/","standalone"))
        for icon in manifest["icons"]:
            headers,data=self.request(icon["src"])
            self.assertEqual(headers.get_content_type(),"image/png")
            self.assertEqual("%dx%d"%unpack(">II",data[16:24]),icon["sizes"])

    def test_download_only_release_names(self):
        (self.root/"local.key").write_text("private")
        name=distribution.FILES["mac-arm64"]
        payload=b"temporary-release"*50000
        (self.packages/name).write_bytes(payload)
        (self.packages/"private.db").write_text("private")
        _,page=self.request("/install")
        self.assertIn(name.encode(),page)
        self.assertNotIn(b"private.db",page)
        self.assertNotIn(b"local.key",page)
        headers,data=self.request("/download/"+name)
        self.assertEqual(headers["Content-Disposition"],'attachment; filename="'+name+'"')
        self.assertEqual(hashlib.sha256(payload).digest(),hashlib.sha256(data).digest())
        self.request("/download/"+name,{"Sec-Fetch-Site":"cross-site"},status=403)
        for url in ("../local.key","%2e%2e/local.key","x/"+name,"private.db",""):
            self.request("/download/"+url,status=404)

    def test_portable_index_avoids_local_server_credentials(self):
        doc=distribution.landing(standalone=True,control="sensitive")
        self.assertNotIn(b"sensitive",doc)
        self.assertNotIn(b'rel="manifest"',doc)
        self.assertIn(b'href="static/install.css"',doc)
        self.assertIn(b'src="static/install.js"',doc)

    def test_stop_is_opt_in_origin_and_session_bound(self):
        headers={"X-Paper":"1","Content-Type":"application/json","Origin":f"http://127.0.0.1:{self.port}"}
        payload=json.dumps({"control":"test-only"})
        self.request("/api/stop-service",headers,payload,403)
        self.server.control="test-only"
        self.request("/api/stop-service",{**headers,"Origin":"https://example.invalid"},payload,403)
        self.request("/api/stop-service",headers,"{}",403)
        self.assertIn(b'test-only',self.request("/install")[1])
        self.request("/api/stop-service",headers,payload)
        self.thread.join(1)
        self.assertFalse(self.thread.is_alive())
