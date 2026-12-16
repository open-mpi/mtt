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
# @addtogroup Provision
# [Ordering 200] Provisioning stage
# @}
class ProvisionMTTStage(MTTPlugin):
    def __init__(self):
        # initialise parent class
        MTTPlugin.__init__(self)
    def print_name(self):
        print("Provisioning stage")

    def ordering(self):
        return 200
