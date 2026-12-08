"""A small ZIM archive served by one Loom node and read by another, over Reticulum, with Loom's Pages plugin."""
import os, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "meshfu-loom", "tests"))
from test_network import net, wait   # noqa: E402,F401  (net is a fixture)

from libzim.writer import Creator, Hint, Item, StringProvider   # noqa: E402

ARTICLES = {
    "Water": ("Water", "<html><head><title>Water</title></head><body><h1>Water</h1><p>Boil water for <b>one minute</b> to make it safe. "
                       "See also <a href=\"Fire\">making a fire</a> and <a href=\"https://example.org/x\">the web</a>.</p>"
                       "<ul><li>Filter first</li><li>Then boil</li></ul><script>alert(1)</script></body></html>"),
    "Fire": ("Fire", "<html><body><h2>Fire</h2><p>" + "A fire needs fuel, heat and air. " * 400 + "</p></body></html>"),
}


class Page(Item):
    def __init__(self, path, title, content):
        super().__init__()
        self.p, self.t, self.c = path, title, content

    def get_path(self): return self.p
    def get_title(self): return self.t
    def get_mimetype(self): return "text/html"
    def get_contentprovider(self): return StringProvider(self.c)
    def get_hints(self): return {Hint.FRONT_ARTICLE: True}


def make_zim(path):
    with Creator(str(path)).config_indexing(True, "eng") as c:
        c.set_mainpath("Water")
        for p, (t, h) in ARTICLES.items():
            c.add_item(Page(p, t, h))
        for k, v in (("Title", "Test knowledge"), ("Description", "Two articles"), ("Language", "eng"), ("Creator", "test"),
                     ("Publisher", "test"), ("Name", "test_en"), ("Date", "2026-12-08")):
            c.add_metadata(k, v)


def test_library_over_reticulum(net, tmp_path):
    a = net("Alpha", server=True, transport=True, plugins=["library"])
    b = net("Bravo", plugins=["pages"])
    folder = tmp_path / "zims"
    folder.mkdir()
    make_zim(folder / "test.zim")
    s = a.http.put("/api/plugins/library/settings", json={"folder": str(folder), "name": "Test library", "announce_every_min": 1, "part_kb": 4}).json()
    z = s["archives"][0]
    assert z["title"] == "Test knowledge" and z["articles"] == 2 and z["fulltext"] is True and z["main"] == "Water"
    assert a.http.put("/api/plugins/library/settings", json={"folder": "/no/such/place"}).status_code == 400
    assert a.http.get("/api/plugin-panels/library").text.lstrip().startswith("<!DOCTYPE html>")
    md = a.get("/api/plugins/library/preview", z=z["id"], p="Water")["micron"]
    assert ">Water" in md and "`!one minute`!" in md and "`[making a fire`:/page/a.mu`z=%s|p=Fire]" % z["id"] in md
    assert "alert" not in md and "example.org" not in md and "the web" in md and "• Filter first" in md

    nodes = wait(lambda: [n for n in b.get("/api/plugins/pages/nodes") if n["hash"] == s["address"]], 150)
    assert nodes[0]["name"] == "Test library"

    def fetch(path, fields=None, seconds=90):
        n = b.post("/api/plugins/pages/ask", {"node": s["address"], "path": path, "fields": fields or {}}).json()["ask"]
        t = time.time()
        while time.time() - t < seconds:
            r = b.http.get("/api/plugins/pages/answer/%s" % n)
            if r.is_success:
                return r.json()
            time.sleep(1)
        raise AssertionError("no answer for " + path)
    start = fetch("/page/index.mu")["text"]
    assert ">Test library" in start and "Test knowledge" in start and "`<24|q`>" in start
    found = fetch("/page/search.mu", {"var_z": z["id"], "field_q": "fire"})["text"]
    assert "/page/a.mu`z=%s|p=Fire" % z["id"] in found
    art = fetch("/page/a.mu", {"var_z": z["id"], "var_p": "Fire"})["text"]
    assert ">Fire" in art and "part 1 of" in art and "Next part (2 of" in art
    two = fetch("/page/a.mu", {"var_z": z["id"], "var_p": "Fire", "var_s": "1"})["text"]
    assert "part 2 of" in two and "Previous part" in two
    for t in (art, two):                                    # one long paragraph, cut into parts of about the size set
        assert len(t.encode()) < 4 * 1024 + 600
    gone = fetch("/page/a.mu", {"var_z": z["id"], "var_p": "Nowhere"})["text"]
    assert ">Not found" in gone
