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

## @addtogroup Stages
# @{
# @addtogroup LauncherDefaults
# [Ordering 490] Allow a user to set default values for a specific launcher
# @}
class LauncherDefaultsMTTStage(MTTPlugin):
    def __init__(self):
        # initialise parent class
        MTTPlugin.__init__(self)
    def print_name(self):
        print("Allow a user to set default values for a specific launcher")

    def ordering(self):
        return 490
