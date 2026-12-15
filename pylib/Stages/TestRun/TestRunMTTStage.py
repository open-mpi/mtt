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
# @addtogroup TestRun
# [Ordering 500] Run test software package
# @}
class TestRunMTTStage(MTTPlugin):
    def __init__(self):
        # initialise parent class
        MTTPlugin.__init__(self)
    def print_name(self):
        print("Run test software package")

    def ordering(self):
        return 500
