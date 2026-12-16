"""#210 (upstream shred86 issue 91): the Earth preview window bound
self.delPol on macOS before Python 3.13, a method only the custom zone
window has, so the window never opened there."""
import ast
import os

SRC = os.path.join(os.path.dirname(__file__), "..", "src", "O4_GUI_Utils.py")


def _methods_and_bound():
    tree = ast.parse(open(SRC, encoding="utf-8").read())
    for cls in tree.body:
        if isinstance(cls, ast.ClassDef):
            methods = {f.name for f in cls.body
                       if isinstance(f, ast.FunctionDef)}
            bound = {n.args[1].attr for n in ast.walk(cls)
                     if isinstance(n, ast.Call)
                     and getattr(n.func, "attr", None) == "bind"
                     and len(n.args) > 1
                     and isinstance(n.args[1], ast.Attribute)
                     and isinstance(n.args[1].value, ast.Name)
                     and n.args[1].value.id == "self"}
            yield (cls.name, methods, bound)


def test_every_bound_method_exists_in_its_class():
    missing = [(c, b) for (c, methods, bound) in _methods_and_bound()
               for b in bound if b not in methods]
    assert missing == []
