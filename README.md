# MeshFu Loom Library

A plugin for [MeshFu Loom](https://github.com/meshfu-hq/meshfu-loom) that serves ZIM archives (Wikipedia, Wiktionary,
WikiHow, Stack Exchange sites, medical and survival references from the Kiwix library, and any other ZIM file) to
Nomad Network, MeshChat and Loom users over Reticulum, with no internet.

It is a separate package because it uses libzim, which is GPL-3.0; Loom itself is MIT. This package is
GPL-3.0-or-later.

Install [MeshFu Loom](https://github.com/meshfu-hq/meshfu-loom) first, then this plugin from its release on GitHub
(version 0.99, a testing preview; neither is on PyPI yet):

    pip install https://github.com/meshfu-hq/meshfu-loom-library/releases/download/v0.99.0/meshfu_loom_library-0.99.0-py3-none-any.whl

Then switch on "Library" under Settings, Plugins in Loom's page and restart. Put `.zim` files in the folder the
Library tab shows (or choose another folder there). The library is a Nomad Network node of its own, with its own
address and name, so it does not clash with Loom's Page hosting plugin.

What readers get:

- a start page listing the archives, each with a search box,
- articles converted to Micron (headings, paragraphs, lists, links between articles), cut into parts that fit a slow
  link, with a link to the next part,
- title search (and full-text search where the archive has an index).

Pictures, video and scripts in the archives are left out: they are too big for most Reticulum links.
