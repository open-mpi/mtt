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

# Plugin base class and plugin registry for MTT. These replace the
# yapsy IPlugin and PluginManager classes, which no longer work with
# Python 3.12+ because yapsy depends on the removed "imp" module.
#
# The registry keeps the yapsy method names (getPluginsOfCategory,
# getPluginByName, activatePluginByName, getAllPlugins) and the
# yapsy PluginInfo attributes that MTT uses, so existing callers and
# out-of-tree plugin directories keep working unchanged.
#
# Note: this file must not have "Stage", "Tool", or "Utility" in its
# name, or LoadClasses will treat it as a category base class.

import configparser
import importlib.util
import itertools
import logging
import sys
from pathlib import Path

log = logging.getLogger("mtt.plugins")

# suffix for the unique sys.modules names of loaded plugin modules
_moduleCounter = itertools.count()


# Load a python source file as a module and register it in
# sys.modules under the given name, as imp.load_source did. Code
# elsewhere can then import the module by that name - e.g., plugins
# do "from FetchMTTTool import *" after LoadClasses loads it here.
def loadSource(name, path, submodule_search_locations=None):
    spec = importlib.util.spec_from_file_location(name, str(path),
                                                  submodule_search_locations=submodule_search_locations)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    return module


class MTTPlugin(object):
    # class-level default so subclasses that never call
    # MTTPlugin.__init__ still report a valid activation state
    is_activated = False

    def __init__(self):
        self.is_activated = False

    def activate(self):
        self.is_activated = True

    def deactivate(self):
        self.is_activated = False


class PluginInfo(object):
    def __init__(self, name, module_name, path):
        # the [Core] Name from the plugin descriptor
        self.name = name
        # the [Core] Module from the plugin descriptor (file stem)
        self.module_name = module_name
        # path to the plugin descriptor
        self.path = path
        self.categories = []
        self.plugin_object = None

    def _getIsActivated(self):
        return self.plugin_object.is_activated

    is_activated = property(fget=_getIsActivated)


class PluginRegistry(object):
    # categories maps a category name to its base class, as built by
    # LoadClasses (e.g., "Fetch" -> FetchMTTTool). plugindirs is
    # searched in order, and the first plugin found for a given name
    # wins, so earlier directories can override later ones.
    #
    # moduleCache holds the plugin modules already imported, keyed by
    # resolved file path. TestDef builds separate registries for
    # stages, tools, and utilities that all scan the same directories,
    # and passes them one shared dict so each plugin file is only
    # executed once.
    def __init__(self, categories, plugindirs, moduleCache=None, descriptor_ext="yapsy-plugin"):
        self.categories = categories
        self.plugindirs = plugindirs
        self.moduleCache = moduleCache if moduleCache is not None else {}
        self.descriptor_ext = descriptor_ext
        self.category_mapping = {}
        for category in categories:
            self.category_mapping[category] = []
        # all loaded plugins, in load order
        self.plugins = []

    def collectPlugins(self):
        seen = set()
        for dirPath in self.plugindirs:
            if not Path(dirPath).is_dir():
                continue
            for descriptor in sorted(Path(dirPath).rglob("*." + self.descriptor_ext)):
                descriptor = descriptor.resolve()
                # a directory may be listed twice, or be nested
                # inside another plugin directory
                if descriptor in seen:
                    continue
                seen.add(descriptor)
                self._loadPlugin(descriptor)
        return

    def _readDescriptor(self, descriptor):
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(descriptor)
            name = parser.get("Core", "Name").strip()
            module_name = parser.get("Core", "Module").strip()
        except configparser.Error:
            log.error("Unable to parse plugin descriptor: %s" % descriptor, exc_info=True)
            return None, None
        return name, module_name

    def _importModule(self, module_name, descriptor):
        # the module is either a single file or a package directory
        modpath = descriptor.parent / (module_name + ".py")
        search_locations = None
        if not modpath.is_file():
            pkgdir = descriptor.parent / module_name
            modpath = pkgdir / "__init__.py"
            search_locations = [str(pkgdir)]
            if not modpath.is_file():
                log.error("Plugin module %s for descriptor %s not found" % (module_name, descriptor))
                return None
        modpath = modpath.resolve()
        if modpath in self.moduleCache:
            return self.moduleCache[modpath]
        # load under a unique name so that a plugin overriding a
        # built-in one of the same module name doesn't collide with
        # it in sys.modules
        uniqname = "mtt_plugin_%s_%d" % (module_name, next(_moduleCounter))
        try:
            module = loadSource(uniqname, modpath, search_locations)
        except Exception:
            log.error("Unable to import plugin: %s" % modpath, exc_info=True)
            module = None
        # also cache failures so a broken plugin is only reported once
        self.moduleCache[modpath] = module
        return module

    def _findPluginClass(self, module):
        # find the first class defined in this module (not imported
        # into it, as the category base classes are) that subclasses
        # one of our category base classes
        for attr in dir(module):
            cls = getattr(module, attr)
            if not isinstance(cls, type) or cls.__module__ != module.__name__:
                continue
            categories = [cat for cat, base in self.categories.items()
                          if issubclass(cls, base) and cls is not base]
            if categories:
                return cls, categories
        return None, []

    def _loadPlugin(self, descriptor):
        name, module_name = self._readDescriptor(descriptor)
        if name is None:
            return
        module = self._importModule(module_name, descriptor)
        if module is None:
            return
        cls, categories = self._findPluginClass(module)
        if cls is None:
            # not an error - the plugin likely belongs to one of the
            # other registries
            return
        try:
            obj = cls()
        except Exception:
            log.error("Unable to create plugin object: %s" % descriptor, exc_info=True)
            return
        info = PluginInfo(name, module_name, str(descriptor))
        info.plugin_object = obj
        info.categories = categories
        for category in categories:
            self.category_mapping[category].append(info)
        self.plugins.append(info)
        return

    def getAllPlugins(self):
        return list(self.plugins)

    def getPluginsOfCategory(self, category_name):
        # raises KeyError for an unknown category, as yapsy did
        return self.category_mapping[category_name][:]

    def getPluginByName(self, name, category="Default"):
        # Match the descriptor Name, the module name, or print_name().
        # yapsy only matched the descriptor Name, but INI files select
        # plugins by print_name() (e.g., "plugin = Git" for the plugin
        # whose descriptor Name is "Git Plugin") while the executor is
        # selected by its module name (e.g., "sequential").
        if category in self.category_mapping:
            for item in self.category_mapping[category]:
                if name == item.name or name == item.module_name or \
                   name == item.plugin_object.print_name():
                    return item
        return None

    def activatePluginByName(self, name, category="Default"):
        # returns the activated plugin object, or None if not found
        item = self.getPluginByName(name, category)
        if item is not None:
            item.plugin_object.activate()
            return item.plugin_object
        return None
