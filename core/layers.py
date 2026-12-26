"""Keep hidden layers hidden when pages are copied to another PDF.

MuPDF copies the layers a page uses, but not the PDF's list that says which of them are switched off.
"""
import re

from . import spoken

MARK, AUTO = "EditPdfLayer", "EditPdfAuto"
REF = re.compile(r"(\d+) \d+ R\b")


def shown(doc):
    """{layer: whether it shows}. PyMuPDF's get_ocgs() calls most hidden layers "on"."""
    layers = doc.get_ocgs()
    state = doc.get_layer() or {} if layers else {}
    if state.get("basestate") == "OFF":
        return {x: x in state.get("on", ()) for x in layers}
    return {x: x not in state.get("off", ()) for x in layers}


def mark(doc):
    """Note on each layer whether it shows, before its page is copied. Returns whether there are any, and keep() is needed."""
    state = shown(doc)
    auto = REF.findall(doc.xref_get_key(doc.pdf_catalog(), "OCProperties/D/AS")[1]) if state else ()
    for x, on in state.items():
        doc.xref_set_key(x, MARK, "/ON" if on else "/OFF")
        if str(x) in auto:   # its own settings decide, such as "only when printed"
            doc.xref_set_key(x, AUTO, "true")
    return bool(state)


def keep(doc):
    """List the copied layers. Those the PDF had already stay as they are."""
    lists, auto = {"ON": "", "OFF": ""}, ""
    for x in range(1, doc.xref_length()):
        kind, state = doc.xref_get_key(x, MARK)
        if kind == "name":
            lists[state[1:]] += f" {x} 0 R"
            doc.xref_set_key(x, MARK, "null")
            if doc.xref_get_key(x, AUTO)[0] != "null":
                auto += f" {x} 0 R"
                doc.xref_set_key(x, AUTO, "null")
    root, every = doc.pdf_catalog(), lists["ON"] + lists["OFF"]
    if not every:
        return
    if doc.xref_get_key(root, "OCProperties/D")[0] == "null":
        doc.xref_set_key(root, "OCProperties", "<</D<<>>>>")
    when = "".join(f"<</Event/{e}/Category[/{e}]/OCGs[{auto}]>>" for e in ("View", "Print")) if auto else ""
    for key, more in (("OCGs", every), ("D/ON", lists["ON"]), ("D/OFF", lists["OFF"]), ("D/Order", every), ("D/AS", when)):
        x, path = spoken.find(doc, root, "OCProperties", *key.split("/")[:-1])
        path += key.split("/")[-1]
        kind, old = doc.xref_get_key(x, path)
        if kind == "xref":
            old = doc.xref_object(int(old.split()[0]), compressed=True)
        if more:
            doc.xref_set_key(x, path, f"[{old[1:-1] if old[:1] == '[' else ''}{more}]")
