#!/usr/bin/env python3
#
# Copyright (c) 2026      Triad National Security, LLC. All rights
#                         reserved.
# $COPYRIGHT$
#
# Additional copyrights may follow
#
# $HEADER$
#

# run this via pytest
# export MTT_HOME=/path/to/mtt
# pytest ./test_MTTPlugin.py
#   add the -s argument to display print lines
#   add the -v argument to be verbose
# ie  pytest -sv ./test_MTTPlugin.py
import importlib.util
import os
import sys
import textwrap
from pathlib import Path
import pytest
sys.path.append(os.path.join(os.environ['MTT_HOME'], "pylib/System"))
from MTTPlugin import MTTPlugin, PluginRegistry

PYLIB = os.path.join(os.environ['MTT_HOME'], "pylib")

#----------------------------------------------------------------------
# Synthetic plugin tree: one category base class (FooMTTTool) and a
# handful of plugins exercising the loader's edge cases.
#----------------------------------------------------------------------

PLUGIN = """
    from FooMTTTool import *
    class {cls}(FooMTTTool):
        def print_name(self):
            return "{cls}"
        def where(self):
            return "{where}"
"""

def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text))

def descriptor(path, name, module):
    # the '%' checks that descriptors are read without interpolation
    write(path, "[Core]\nName = %s\nModule = %s\n\n"
                "[Documentation]\nDescription = 100%% literal\n" % (name, module))

@pytest.fixture
def tree(tmp_path):
    # category base class, registered in sys.modules under its stem
    # as LoadClasses does so plugins can star-import it
    write(tmp_path / "base/FooMTTTool.py", """
        from MTTPlugin import MTTPlugin
        class FooMTTTool(MTTPlugin):
            def __init__(self):
                MTTPlugin.__init__(self)
    """)
    spec = importlib.util.spec_from_file_location("FooMTTTool", str(tmp_path / "base/FooMTTTool.py"))
    base = importlib.util.module_from_spec(spec)
    sys.modules["FooMTTTool"] = base
    spec.loader.exec_module(base)

    builtin = tmp_path / "builtin"
    user = tmp_path / "user"
    write(builtin / "Bar.py", PLUGIN.format(cls="Bar", where="builtin"))
    descriptor(builtin / "Bar.yapsy-plugin", "Bar Plugin", "Bar")
    write(user / "Bar.py", PLUGIN.format(cls="Bar", where="user"))
    descriptor(user / "Bar.yapsy-plugin", "Bar Plugin", "Bar")
    # plugin packaged as a directory
    write(builtin / "Pkg/__init__.py", PLUGIN.format(cls="Pkg", where="builtin"))
    descriptor(builtin / "Pkg.yapsy-plugin", "Pkg", "Pkg")
    # subclass that never calls the base class __init__
    write(builtin / "NoInit.py", """
        from FooMTTTool import *
        class NoInit(FooMTTTool):
            def __init__(self):
                pass
            def print_name(self):
                return "NoInit"
    """)
    descriptor(builtin / "NoInit.yapsy-plugin", "NoInit", "NoInit")
    # broken plugins that must be skipped without aborting the load
    write(builtin / "Broken.py", "raise RuntimeError('boom')\n")
    descriptor(builtin / "Broken.yapsy-plugin", "Broken", "Broken")
    descriptor(builtin / "Missing.yapsy-plugin", "Missing", "Missing")
    write(builtin / "bad.yapsy-plugin", "not an ini file\n")

    yield {"Foo": base.FooMTTTool}, user, builtin
    del sys.modules["FooMTTTool"]

def registry(tree, *dirs):
    cats, user, builtin = tree
    r = PluginRegistry(cats, [str(d) for d in dirs])
    r.collectPlugins()
    return r

def test_pluginDirOverridesBuiltin(tree):
    cats, user, builtin = tree
    # TestDef puts --plugin-dir entries ahead of pylib
    r = registry(tree, user, builtin)
    assert r.getPluginByName("Bar", "Foo").plugin_object.where() == "user"
    r = registry(tree, builtin, user)
    assert r.getPluginByName("Bar", "Foo").plugin_object.where() == "builtin"

def test_brokenPluginsSkipped(tree):
    cats, user, builtin = tree
    r = registry(tree, builtin)
    names = sorted(p.plugin_object.print_name() for p in r.getPluginsOfCategory("Foo"))
    print("--->loaded:", names)
    assert names == ["Bar", "NoInit", "Pkg"]

def test_duplicateAndMissingDirs(tree):
    cats, user, builtin = tree
    r = registry(tree, builtin, builtin, builtin.parent / "nonexistent")
    assert len(r.getAllPlugins()) == 3

def test_lookupKeys(tree):
    cats, user, builtin = tree
    r = registry(tree, builtin)
    bar = r.getPluginByName("Bar", "Foo")
    # print_name, module name, and descriptor Name all resolve
    assert bar is not None
    assert r.getPluginByName("Bar Plugin", "Foo") is bar
    assert r.getPluginByName("nope", "Foo") is None
    assert r.getPluginByName("Bar", "NoSuchCategory") is None

def test_unknownCategoryRaises(tree):
    # yapsy raised KeyError here and callers rely on it
    r = registry(tree, tree[2])
    with pytest.raises(KeyError):
        r.getPluginsOfCategory("NoSuchCategory")

def test_activation(tree):
    cats, user, builtin = tree
    r = registry(tree, builtin)
    noinit = r.getPluginByName("NoInit", "Foo")
    assert noinit.is_activated is False
    assert noinit._getIsActivated() is False
    assert r.activatePluginByName("NoInit", "Foo") is noinit.plugin_object
    assert noinit.is_activated is True
    noinit.plugin_object.deactivate()
    assert noinit.is_activated is False
    assert r.activatePluginByName("nope", "Foo") is None

def test_sharedModuleCache(tree):
    cats, user, builtin = tree
    cache = {}
    r1 = PluginRegistry(cats, [str(builtin)], cache)
    r1.collectPlugins()
    r2 = PluginRegistry(cats, [str(builtin)], cache)
    r2.collectPlugins()
    # each file is imported once, so both registries see the same class
    assert type(r1.getPluginByName("Bar", "Foo").plugin_object) is \
           type(r2.getPluginByName("Bar", "Foo").plugin_object)
    assert all(p.plugin_object.__class__.__module__.startswith("mtt_plugin_")
               for p in r1.getAllPlugins())

#----------------------------------------------------------------------
# The real pylib tree
#----------------------------------------------------------------------

@pytest.fixture(scope="module")
def pylib():
    from LoadClasses import LoadClasses
    loader = LoadClasses()
    loader.load(PYLIB)
    cache = {}
    regs = {}
    for kind, cats in (("stages", loader.stages), ("tools", loader.tools),
                       ("utilities", loader.utilities)):
        regs[kind] = PluginRegistry(cats, [PYLIB], cache)
        regs[kind].collectPlugins()
    return loader, regs, cache

def test_pylibAllPluginsLoad(pylib):
    loader, regs, cache = pylib
    failed = [str(path) for path, module in cache.items() if module is None]
    assert failed == []
    descriptors = list(Path(PYLIB).rglob("*.yapsy-plugin"))
    total = sum(len(r.getAllPlugins()) for r in regs.values())
    assert total == len(descriptors)

def test_pylibLookups(pylib):
    loader, regs, cache = pylib
    # names that TestDef and the executors look up directly
    expected = [("utilities", "Logger", "Base", "Logger"),
                ("utilities", "ElkLogger", "Base", "ElkLogger"),
                ("tools", "sequential", "Executor", "SequentialEx"),
                ("tools", "combinatorial", "Executor", "CombinatorialEx"),
                ("tools", "Harasser", "Harasser", "Harasser"),
                ("tools", "Git", "Fetch", "Git"),
                ("stages", "TextFile", "Reporter", "TextFile")]
    for kind, name, cat, cls in expected:
        info = regs[kind].getPluginByName(name, cat)
        assert info is not None, (name, cat)
        assert type(info.plugin_object).__name__ == cls

def test_pylibActivateDeactivate(pylib):
    # plugins call MTTPlugin.activate(self) through the name they
    # star-import from their base class module, which only fails
    # (NameError) when the method actually runs
    loader, regs, cache = pylib
    for kind, r in regs.items():
        for info in r.getAllPlugins():
            obj = info.plugin_object
            assert isinstance(obj, MTTPlugin), info.path
            obj.activate()
            assert info.is_activated, info.path
            obj.deactivate()
            assert not info.is_activated, info.path

def test_pylibMatchesYapsy(pylib):
    # yapsy needs the removed imp module, so this only runs on
    # Python 3.11 and earlier
    PluginManager = pytest.importorskip("yapsy.PluginManager").PluginManager
    loader, regs, cache = pylib
    def summary(mgr, cats):
        return {c: sorted((p.name, type(p.plugin_object).__name__)
                          for p in mgr.getPluginsOfCategory(c)) for c in cats}
    for kind, cats in (("stages", loader.stages), ("tools", loader.tools),
                       ("utilities", loader.utilities)):
        y = PluginManager(None, [PYLIB], None, None)
        y.setCategoriesFilter(cats)
        y.collectPlugins()
        assert summary(regs[kind], cats) == summary(y, cats), kind
