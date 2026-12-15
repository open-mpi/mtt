#!/usr/bin/env python3
#
# Copyright (c) 2015-2018 Intel, Inc. All rights reserved.
# $COPYRIGHT$
#
# Additional copyrights may follow
#
# $HEADER$
#


from MTTPlugin import MTTPlugin

## @addtogroup Tools
# @{
# @addtogroup CNC
# Comand and control tools for system managment
# @}
class CNCMTTTool(MTTPlugin):
    def __init__(self):
        # initialise parent class
        MTTPlugin.__init__(self)

    def print_name(self):
        print("CNC")

