"""Library: ZIM archives (Wikipedia and the like) served as Nomad Network pages over Reticulum, from a node of its
own (its own identity, address and name), so readers with Nomad Network, MeshChat or Loom can look things up with
no internet.

Pages:
  /page/index.mu    the archives, each with a search box
  /page/search.mu   q (a field) and z (the archive): titles first, full text where the archive has an index
  /page/a.mu        z (the archive), p (the article's path in it), s (the part): an article in Micron
  /page/random.mu   z: a random article

SPDX-License-Identifier: GPL-3.0-or-later (libzim is GPL-3.0)."""
import hashlib, html, html.parser, json, os, posixpath, re, threading, time, urllib.parse

PLUGIN = {"requires": ["files:read", "network:raw"], "id": "library", "title": "Library",
          "description": "Serve ZIM archives (Wikipedia and the like) as pages anyone on the mesh can read.", "panel": "library.html"}
DEFAULTS = {"name": "Library", "folder": "", "announce_every_min": 360, "part_kb": 6}
PAGES = ("/page/index.mu", "/page/search.mu", "/page/a.mu", "/page/random.mu")
RESULTS = 20


def esc(text):
    """Text as Micron shows it: a backtick starts formatting, so it is escaped."""
    return str(text).replace("\\", "\\\\").replace("`", "\\`")


def link(label, path, **vars_):
    """A Micron link to one of this node's pages, with variables (Nomad Network sends them as var_<name>)."""
    v = "|".join("%s=%s" % (k, urllib.parse.quote(str(x), safe="")) for k, x in vars_.items())
    return "`[%s`:%s%s]" % (esc(label).replace("]", ")").replace("`", "'"), path, "`" + v if v else "")


def _results(search):
    """The first results of a libzim search (get_results in libzim 4, getResults before)."""
    fn = getattr(search, "get_results", None) or getattr(search, "getResults")
    return fn(0, RESULTS)


class ToMicron(html.parser.HTMLParser):
    """An article's HTML as Micron: headings, paragraphs, list items, tables as lines, links between articles."""
    SKIP = {"script", "style", "noscript", "sup", "figure", "audio", "video", "math", "svg", "head", "title", "nav"}
    BLOCK = {"p", "div", "br", "tr", "table", "ul", "ol", "dl", "dd", "dt", "blockquote", "section", "pre", "caption", "figcaption"}

    def __init__(self, base, make_link):
        super().__init__(convert_charrefs=True)
        self.base, self.make_link = base, make_link
        self.lines, self.cur, self.skip, self.href, self.heading = [], [], 0, None, 0

    def flush(self):
        text = re.sub(r"[ \t\r\n]+", " ", "".join(self.cur)).strip()
        self.cur = []
        if text:
            self.lines.append(text)
        elif self.lines and self.lines[-1] != "":
            self.lines.append("")

    def handle_starttag(self, tag, attrs):
        if self.skip or tag in self.SKIP:
            self.skip += 1 if tag in self.SKIP else 0
            return
        a = dict(attrs)
        if tag in ("h1", "h2", "h3", "h4"):
            self.flush()
            self.heading = min(int(tag[1]), 3)
            self.cur.append(">" * self.heading)
        elif tag == "li":
            self.flush()
            self.cur.append("• ")
        elif tag in self.BLOCK:
            self.flush()
        elif tag in ("td", "th"):
            self.cur.append(" | " if self.cur else "")
        elif tag == "a" and a.get("href"):
            self.href = a["href"]
            self.cur.append("\x00")                        # where the link's text starts
        elif tag in ("b", "strong") and not self.heading:
            self.cur.append("`!")
        elif tag in ("i", "em") and not self.heading:
            self.cur.append("`*")

    def handle_endtag(self, tag):
        if self.skip:
            if tag in self.SKIP:
                self.skip -= 1
            return
        if tag in ("h1", "h2", "h3", "h4"):
            self.flush()
            self.lines.append("<")                          # back to body text
            self.heading = 0
        elif tag in ("li",) or tag in self.BLOCK:
            self.flush()
        elif tag == "a" and self.href is not None:
            joined = "".join(self.cur)
            i = joined.rfind("\x00")
            label = re.sub(r"\s+", " ", joined[i + 1:]).strip()
            plain = label.replace("`!", "").replace("`*", "").replace("\\`", "'").replace("]", ")").replace("`", "'")
            target = self.make_link(self.href) if plain else None
            self.cur = [joined[:i], "`[%s`:%s]" % (plain, target) if target else label]
            self.href = None
        elif tag in ("b", "strong") and not self.heading:
            self.cur.append("`!")
        elif tag in ("i", "em") and not self.heading:
            self.cur.append("`*")

    def handle_data(self, data):
        if not self.skip:
            self.cur.append(esc(data.replace("\x00", "")))

    def result(self):
        self.flush()
        out, blank = [], False
        for line in self.lines:
            if line == "":
                if not blank and out:
                    out.append("")
                blank = True
            else:
                out.append(line)
                blank = False
        return "\n".join(out).strip() + "\n"


class Library:
    def __init__(self, loom):
        import libzim                                       # noqa: F401  (fails early, with a clear error, when missing)
        self.loom, self.engine, self.RNS = loom, loom.engine, loom.RNS
        self.path = os.path.join(loom.data_dir, "settings.json")
        self.cfg = dict(DEFAULTS, folder=os.path.join(loom.data_dir, "zim"))
        if os.path.isfile(self.path):
            with open(self.path, encoding="utf-8") as fh:
                self.cfg.update({k: v for k, v in json.load(fh).items() if k in DEFAULTS})
        os.makedirs(self.cfg["folder"], exist_ok=True)
        self.archives, self.lock, self.running = {}, threading.Lock(), True
        self.counts = {"pages": 0, "searches": 0}
        RNS = self.RNS
        self.identity = self._identity()
        self.dest = RNS.Destination(self.identity, RNS.Destination.IN, RNS.Destination.SINGLE, "nomadnetwork", "node")
        for p in PAGES:
            self.dest.register_request_handler(p, response_generator=self._answer, allow=RNS.Destination.ALLOW_ALL)
        self.scan()
        self.announce()
        r = loom.router
        for path, fn, methods in (("/status", self.status, ["GET"]), ("/settings", self.set, ["PUT"]), ("/rescan", self.rescan, ["POST"]),
                                  ("/announce", self.announce_now, ["POST"]), ("/preview", self.preview, ["GET"])):
            r.add_api_route(path, fn, methods=methods)
        threading.Thread(target=self._timer, daemon=True, name="loom-library").start()

    def _identity(self):
        p = os.path.join(self.loom.data_dir, "identity")
        if os.path.isfile(p):
            return self.RNS.Identity.from_file(p)
        ident = self.RNS.Identity()
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(ident.get_private_key())
        return ident

    # ---- the archives
    def scan(self):
        from libzim.reader import Archive
        found = {}
        folder = self.cfg["folder"]
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if not name.endswith(".zim"):
                continue
            full = os.path.join(folder, name)
            zid = hashlib.sha1(name.encode()).hexdigest()[:8]
            try:
                a = Archive(full)
                title = self._meta(a, "Title") or name[:-4]
                found[zid] = {"id": zid, "file": name, "archive": a, "title": title, "description": self._meta(a, "Description"),
                              "language": self._meta(a, "Language"), "articles": a.article_count, "size": os.path.getsize(full),
                              "fulltext": bool(a.has_fulltext_index), "main": a.main_entry.get_item().path if a.has_main_entry else None}
            except Exception as e:
                found[zid] = {"id": zid, "file": name, "error": str(e)[:200]}
        with self.lock:
            self.archives = found

    @staticmethod
    def _meta(a, key):
        try:
            return bytes(a.get_metadata(key)).decode("utf-8", "replace").strip()
        except Exception:
            return ""

    def _zim(self, zid):
        z = self.archives.get(zid or "")
        return z if z and "archive" in z else None

    # ---- pages
    def _answer(self, path, data, request_id, link_id, remote_identity, requested_at):
        try:
            d = data if isinstance(data, dict) else {}
            v = lambda k: urllib.parse.unquote(str(d.get("var_" + k) or d.get("field_" + k) or ""))
            self.counts["pages"] += 1
            if path == "/page/index.mu":
                return self.index().encode("utf-8")
            if path == "/page/search.mu":
                self.counts["searches"] += 1
                return self.search(v("z"), v("q")).encode("utf-8")
            if path == "/page/random.mu":
                z = self._zim(v("z"))
                if not z:
                    return self.index().encode("utf-8")
                return self.article(z["id"], z["archive"].get_random_entry().path).encode("utf-8")
            if path == "/page/a.mu":
                return self.article(v("z"), v("p"), int(v("s") or 0)).encode("utf-8")
        except Exception as e:
            return (">Library\n\nSomething went wrong: %s\n\n%s\n" % (esc(str(e)[:200]), link("Back to the start", "/page/index.mu"))).encode("utf-8")
        return None

    def index(self):
        out = [">" + esc(self.cfg["name"]), ""]
        zims = [z for z in self.archives.values() if "archive" in z]
        if not zims:
            out.append("No archives here yet.")
        for z in zims:
            out += [">>" + esc(z["title"]), "<", esc(z["description"] or ""),
                    "%s articles%s" % (format(z["articles"], ","), ", full-text search" if z["fulltext"] else ""),
                    "Search: `B444`<24|q`>`b " + "`[Search`:/page/search.mu`q|z=%s]" % z["id"],
                    (link("Main page", "/page/a.mu", z=z["id"], p=z["main"]) + "  " if z["main"] else "") + link("A random article", "/page/random.mu", z=z["id"]), ""]
        out += ["-", "Served by MeshFu Loom's Library. Pictures are left out to keep pages small."]
        return "\n".join(out) + "\n"

    def search(self, zid, q):
        z = self._zim(zid)
        if not z:
            return self.index()
        q = q.strip()[:100]
        out = [">Search " + esc(z["title"]), "<", "Search: `B444`<24|q`%s>`b `[Search`:/page/search.mu`q|z=%s]" % (esc(q).replace(">", ""), z["id"]), ""]
        if not q:
            return "\n".join(out + [link("Back", "/page/index.mu")]) + "\n"
        from libzim.search import Query, Searcher
        from libzim.suggestion import SuggestionSearcher
        hits = []
        try:
            s = SuggestionSearcher(z["archive"]).suggest(q)
            hits = list(_results(s))
        except Exception:
            pass
        if not hits and z["fulltext"]:
            try:
                s = Searcher(z["archive"]).search(Query().set_query(q))
                hits = list(_results(s))
            except Exception:
                pass
        if not hits:
            out.append("Nothing found for %s." % esc(q))
        for p in hits:
            try:
                title = z["archive"].get_entry_by_path(p).title
            except Exception:
                title = p
            out.append("• " + link(title or p, "/page/a.mu", z=z["id"], p=p))
        out += ["", link("Back to the start", "/page/index.mu")]
        return "\n".join(out) + "\n"

    def _resolve(self, z, cur, href):
        """An article link inside the archive -> its path there, or None (outside links, pictures, anchors)."""
        u = urllib.parse.urlsplit(href)
        if u.scheme or u.netloc or not u.path:
            return None
        path = posixpath.normpath(posixpath.join(posixpath.dirname(cur), urllib.parse.unquote(u.path))).lstrip("/")
        try:
            e = z["archive"].get_entry_by_path(path)
            item = e.get_item()
            return item.path if item.mimetype.startswith("text/html") else None
        except Exception:
            return None

    def article(self, zid, path, part=0):
        z = self._zim(zid)
        if not z:
            return self.index()
        try:
            entry = z["archive"].get_entry_by_path(path)
        except KeyError:
            return ">Not found\n\nThis archive has no article at %s.\n\n%s\n" % (esc(path), link("Search instead", "/page/search.mu", z=zid, q=posixpath.basename(path).replace("_", " ")))
        item = entry.get_item()
        if not item.mimetype.startswith("text/html"):
            return ">%s\n\nThis is not an article (%s).\n" % (esc(entry.title), esc(item.mimetype))
        def target(href):
            p = self._resolve(z, item.path, href)
            return "/page/a.mu`z=%s|p=%s" % (zid, urllib.parse.quote(p, safe="")) if p else None
        conv = ToMicron(item.path, target)
        conv.feed(bytes(item.content).decode("utf-8", "replace"))
        body = conv.result()
        size = int(self.cfg["part_kb"]) * 1024
        parts, cur = [], []
        lines = []
        for line in body.split("\n"):                       # a long paragraph is cut between words, so no part is too big
            while len(line.encode()) > size // 2:
                cut = line.rfind(" ", 0, size // 2)
                cut = cut if cut > 0 else size // 2
                if line[:cut].count("`[") != line[:cut].count("]") or line[:cut].endswith("\\"):
                    cut = line.find(" ", line.find("]", cut) + 1) if "]" in line[cut:] else cut
                    cut = cut if cut > 0 else len(line)
                lines.append(line[:cut])
                line = line[cut:].lstrip()
            lines.append(line)
        used = 0
        for line in lines:                                  # cut on lines, a part at a time, so a slow link gets some soon
            n = len(line.encode()) + 1
            if cur and used + n > size:                     # this line would make the part too big: it starts the next
                parts.append("\n".join(cur))
                cur, used = [], 0
            cur.append(line)
            used += n
        if cur:
            parts.append("\n".join(cur))
        part = max(0, min(int(part), len(parts) - 1)) if parts else 0
        head = [">" + esc(entry.title), "<", "`F888%s · %s`f" % (esc(z["title"]), "part %d of %d" % (part + 1, len(parts)) if len(parts) > 1 else "one part"), ""]
        nav = []
        if part > 0:
            nav.append(link("Previous part", "/page/a.mu", z=zid, p=item.path, s=part - 1))
        if part + 1 < len(parts):
            nav.append(link("Next part (%d of %d)" % (part + 2, len(parts)), "/page/a.mu", z=zid, p=item.path, s=part + 1))
        nav.append(link("Search", "/page/search.mu", z=zid))
        nav.append(link("Start", "/page/index.mu"))
        return "\n".join(head) + (parts[part] if parts else "(empty)") + "\n\n-\n" + "  ".join(nav) + "\n"

    # ---- announcing
    def announce(self):
        self.dest.announce(app_data=str(self.cfg["name"] or "Library").encode("utf-8"))

    def announce_now(self):
        self.announce()
        return {"announced": True}

    def _timer(self):
        last = time.time()
        while self.running:
            time.sleep(20)
            every = int(self.cfg["announce_every_min"])
            if every and time.time() - last > every * 60:
                last = time.time()
                try:
                    self.announce()
                except Exception:
                    pass

    # ---- the panel's API
    def status(self):
        return {"address": self.dest.hash.hex(), "settings": self.cfg, "counts": self.counts,
                "archives": [{k: v for k, v in z.items() if k != "archive"} for z in self.archives.values()]}

    def rescan(self):
        self.scan()
        return self.status()

    def preview(self, z: str, p: str = "", s: int = 0):
        """An article (or the start page with no z) as readers get it, for the panel."""
        return {"micron": self.article(z, p, s) if z and p else self.index()}

    def set(self, body: dict):
        c = dict(self.cfg)
        if "name" in body:
            n = str(body["name"] or "").strip()[:40]
            if any(ord(ch) < 32 for ch in n):
                raise self.engine.Error("The name has characters that cannot be used.")
            c["name"] = n or "Library"
        if "folder" in body:
            f = os.path.abspath(os.path.expanduser(str(body["folder"] or "").strip() or os.path.join(self.loom.data_dir, "zim")))
            if not os.path.isdir(f):
                raise self.engine.Error("No such folder on the server: %s" % f)
            c["folder"] = f
        if "announce_every_min" in body:
            c["announce_every_min"] = max(0, min(int(body["announce_every_min"]), 24 * 60))
        if "part_kb" in body:
            c["part_kb"] = max(2, min(int(body["part_kb"]), 64))
        self.cfg = c
        tmp = self.path + ".new"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(c, fh, indent=1)
        os.replace(tmp, self.path)
        if "folder" in body:
            self.scan()
        if "name" in body:
            self.announce()                                 # heard by its new name at once
        return self.status()

    def stop(self):
        self.running = False
        try:
            self.RNS.Transport.deregister_destination(self.dest)
        except Exception:
            pass


def setup(loom):
    return Library(loom)
