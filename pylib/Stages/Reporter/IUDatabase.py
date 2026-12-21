# -*- coding: utf-8; tab-width: 4; indent-tabs-mode: f; python-indent: 4 -*-
#
# Copyright (c) 2015-2019 Intel, Inc.  All rights reserved.
# Copyright (c) 2017      IBM Corporation.  All rights reserved.
# Copyright (c) 2021-2022 Triad National Security, LLC. All rights
#                         reserved.
# $COPYRIGHT$
#
# Additional copyrights may follow
#
# $HEADER$
#


import os
import pwd
import requests
import json
import pprint
import re
from datetime import datetime
from requests.auth import HTTPBasicAuth

from ReporterMTTStage import *

from requests.packages.urllib3.exceptions import InsecureRequestWarning
requests.packages.urllib3.disable_warnings(InsecureRequestWarning)

## @addtogroup Stages
# @{
# @addtogroup Reporter
# @section IUDatabase
# MTT Database reporter plugin for the legacy IU submission server
# @param realm              Database name
# @param username           Username to be used for submitting data
# @param password           Password for that username
# @param pwfile             File where password can be found
# @param platform           Name of the platform (cluster) upon which the tests were run
# @param hostname           Name of the hosts involved in the tests (may be regular expression)
# @param url                URL of the database server
# @param debug_filename     Debug output file for server interaction information
# @param keep_debug_files   Retain reporter debug output after execution
# @param debug_server       Ask the server to return its debug output as well
# @param email              Email to which errors are to be sent
# @param dryrun             Print debug without actually submitting to database server
# @}
class IUDatabase(ReporterMTTStage):

    def __init__(self):
        # initialise parent class
        ReporterMTTStage.__init__(self)
        self.options = {}
        self.options['realm'] = (None, "Database name")
        self.options['username'] = (None, "Username to be used for submitting data")
        self.options['password'] = (None, "Password for that username")
        self.options['pwfile'] = (None, "File where password can be found")
        self.options['platform'] = (None, "Name of the platform (cluster) upon which the tests were run")
        self.options['hostname'] = (None, "Name of the hosts involved in the tests (may be regular expression)")
        self.options['url'] = (None, "URL of the database server")
        self.options['debug_filename'] = (None, "Debug output file for server interaction information")
        self.options['keep_debug_files'] = (False, "Retain reporter debug output after execution")
        self.options['debug_server'] = (False, "Ask the server to return its debug output as well")
        self.options['email'] = (None, "Email to which errors are to be sent")
        self.options['debug_screen'] = (False, "Print debug output to screen")
        self.options['dryrun'] = (False, "Print debug without actually submitting to database server")
        self.cmds = {}

    def activate(self):
        # get the automatic procedure from MTTPlugin
        MTTPlugin.activate(self)
        return


    def deactivate(self):
        MTTPlugin.deactivate(self)
        return

    def print_name(self):
        return "IUDatabase"

    def print_options(self, testDef, prefix):
        lines = testDef.printOptions(self.options)
        for line in lines:
            print(prefix + line)
        return

    def execute(self, log, keyvals, testDef):
        # parse the provided keyvals against our options
        testDef.parseOptions(log, self.options, keyvals, self.cmds)
        if self.cmds['dryrun']:
            self.cmds['debug_screen'] = True

        # quick sanity check
        sanity = 0
        if self.cmds['username'] is not None:
            sanity += 1
        if self.cmds['password'] is not None or self.cmds['pwfile'] is not None:
            sanity += 1
        if self.cmds['realm'] is not None:
            sanity += 1
        if 0 < sanity and sanity != 3:
            log['status'] = 1
            log['stderr'] = "MTTDatabase Reporter section",log['section'] + ": if password, username, or realm is specified, they all must be specified."
            return
        try:
            if self.cmds['pwfile'] is not None:
                if os.path.exists(self.cmds['pwfile']):
                    f = open(self.cmds['pwfile'], 'r')
                    password = f.readline().strip()
                    f.close()
                else:
                    log['status'] = 1;
                    log['stderr'] = "Password file " + self.cmds['pwfile'] + " does not exist"
                    return
            elif self.cmds['password'] is not None:
                password = self.cmds['password']
        except KeyError:
            try:
                if self.cmds['password'] is not None:
                    password = self.cmds['password']
            except KeyError:
                pass
        #
        # Setup the JSON data structure
        #
        s = requests.Session()
        # Normalize the base url (drop any trailing slash) so endpoint
        # paths like '/submit' and '/serial' are not prefixed with an
        # empty path segment.
        url = self.cmds['url'].rstrip("/") + "/submit"
        if 0 < sanity and not self.cmds['dryrun']:
            www_auth = HTTPBasicAuth(self.cmds['username'], password)
        else:
            www_auth = None

        # Get a client serial number
        if not self.cmds['dryrun']:
            client_serial = self._get_client_serial(s, self.cmds['url'], www_auth)
            if client_serial < 0:
                print("Error: Unable to get a client serial (rtn=%d)" % (client_serial))

        headers = {}
        headers['content-type'] = 'application/json'

        data = {}

        metadata = {}
        if not self.cmds['dryrun']:
            metadata['client_serial'] = client_serial
        metadata['hostname'] = self._extract_param(testDef.logger, 'Profile:Installed','nodeName')
        metadata['http_username'] = self.cmds['username']
        metadata['local_username'] = pwd.getpwuid(os.getuid()).pw_name
        metadata['mtt_client_version'] = '4.0a1'
        metadata['platform_name'] = self._extract_param(testDef.logger, 'MTTDefaults', 'platform')
        trl = self._extract_param(testDef.logger, 'MTTDefaults', 'trial')
        if trl and trl.lower() != "false":
            metadata['trial'] = 1
        else:
            metadata['trial'] = 0

        # Strategy:
        # For each Test Run section
        #  - Find 'parent' Test Build
        #    - Find 'middleware' MiddlewareBuild (MPI Install)
        #      - Submit MPI Install phase
        #    - Submit Test Build phase
        #  - for each test run result
        #    - Submit Test Run phase
        # Backup strategy 1 (no test run for some reason):
        # - Find Testbuild
        #   - Find 'middleware' MiddlewareBuild (MPI Install)
        #     - Submit MPI Install phase
        #   - Submit Test Build phase
        # Backup stragegy 2 (no test built, probably middleware build failed):
        #  - Find 'middleware' MiddlewareBuild (MPI Install)
        #    - Submit MPI Install phase

        # get the entire log of results
        fullLog = testDef.logger.getLog(None)

        #
        # Dump the entire log
        #
        try:
            pp = pprint.PrettyPrinter(indent=4)
            if self.cmds['debug_screen']:
                print("<<<<<<<<<<<<<<<<<<<<<<<<<>>>>>>>>>>>>>>>>>>>>>>>>>>")
                for lg in fullLog:
                    print("----------------- Section (%s) " % (lg['section']))
                    pp.pprint(lg)
                print("<<<<<<<<<<<<<<<<<<<<<<<<<>>>>>>>>>>>>>>>>>>>>>>>>>>")
        except:
            pass;

        #
        # Process the test run sections
        #
        found_it = False
        for lg in fullLog:
            # Find sections prefixed with 'TestRun'
            if re.match("TestRun", lg['section']):
                found_it = True
                rtn = self._submit_test_run(testDef.logger, lg, metadata, s, url, testDef, www_auth)

        #
        # Well no TestRun section, so try TestBuild
        #
        if found_it == False:
            for lg in fullLog:
                # Find sections prefixed with 'TestBuild'
                if re.match("TestBuild", lg['section']):
                    found_it = True
                    rtn = self._submit_test_build(testDef.logger, lg, metadata, s, url, testDef, www_auth)
        #
        # Well no TestBuild section found, so try MiddlewareBuild
        #
        if found_it == False:
            for lg in fullLog:
                # Find sections prefixed with 'MiddlewareBuild'
                if re.match("MiddlewareBuild", lg['section']):
                    found_it = True
                    rtn = self._submit_install(testDef.logger, lg, metadata, s, url, testDef, www_auth)

        log['status'] = 0
        return

    def _merge_dict(self, x, y):
        z = x.copy()
        z.update(y)
        return z

    def _submit_test_run(self, logger, lg, metadata, s, url, testDef, httpauth=None):
        try:
            if self.cmds['debug_screen']:
                print("----------------- Test Run (%s) " % (lg['section']))
                pp = pprint.PrettyPrinter(indent=4)
                pp.pprint(lg)
        except:
            pass

        # Find 'parent' Test Build - submit
        test_info = self._submit_test_build(logger,
                                      logger.getLog(self._extract_param(logger, lg['section'], 'parent')),
                                      metadata,
                                      s, url, testDef, httpauth)

        if test_info is None:
            return None

        # get the options used to do the run
        try:
            options = lg['options']
        except KeyError:
            return None

        #
        # Prepare to submit
        # JJH Todo fill these fields in
        #
        metadata['phase'] = 'Test Run'

        common_data = {}
        #common_data['mpi_install_id'] = None
        # For now assume that we only had one test_build submitted
        # and all of the tests that follow are from that test_build
        common_data['test_build_id'] = test_info['test_build_id']

        try:
            common_data['numTests'] = lg['numTests']
        except:
            pass

        try:
            common_data['numPass'] = lg['numPass']
        except:
            pass

        try:
            common_data['numSkip'] = lg['numSkip']
        except:
            pass

        try:
            common_data['numFail'] = lg['numFail']
        except:
            pass

        try:
            common_data['numTimed'] = lg['numTimed']
        except:
            pass

        for trun in (lg['testresults'] if 'testresults' in lg else [lg]):
            data = {}

            #data['mpi_install_id'] = common_data['mpi_install_id']
            data['test_build_id'] = common_data['test_build_id']

            try:
                data['launcher'] = options['command']
            except KeyError:
                data['launcher'] = None

            if 'testresults' in lg:
                data['test_name'] = trun['test'].split('/')[-1]
            else:
                data['test_name'] = trun['options']['command'].split('/')[-1]

            # Number of processes field

            try:
                if 'testresults' in lg:
                    data['np'] = trun['np']
                else:
                    data['np'] = 1
            except KeyError:
                data['np'] = 1

            if 'testresults' in lg:
                data['command'] = trun['cmd']
            else:
                data['command'] = trun['options']['command']

            # For now just mark the time when submitted
            data['start_timestamp'] = datetime.utcnow().strftime("%c")

            try:
                status = trun['status']
            except KeyError:
                status = -1

            # the status code is the actual returned exit code
            # from the application - it does not necessarily indicate
            # whether or not the test "succeeded"
            data['exit_value'] = status

            # the test log contains a result flag that indicates if
            # the test "succeeded" or not. Note that a test that
            # was supposed to fail and did fail (returning the
            # expected status) will be flagged as a "success"
            try:
                data['test_result'] = trun['result']
            except KeyError:
                # if the test result wasn't provided, then this
                # is an error and the data must be rejected
                return None

            if data['test_result'] == testDef.MTT_TEST_PASSED:
                data['result_message'] = "Success"
            elif data['test_result'] == testDef.MTT_TEST_FAILED:
                data['result_message'] = "Failed"
                if 'stderr' in lg:
                    # the log should be a list, but it is possible
                    # that it got joined into a single string
                    # somewhere along the way - so handle both
                    # cases here
                    if type(lg['stderr']) is list:
                        lgerr = '\n'.join(lg['stderr'])
                    else:
                        lgerr = lg['stderr']
                    if '[Errno' in lgerr:
                        try:
                            data['exit_value'] = int(lgerr.split("[Errno ")[1].split("]")[0])
                        except:
                            data['exit_value'] = status
                    else:
                        data['exit_value'] = status
            elif data['test_result'] == testDef.MTT_TEST_SKIPPED:
                data['result_message'] = "Skipped"
            elif data['test_result'] == testDef.MTT_TEST_TIMED_OUT:
                data['result_message'] = "Timed Out"
                if 'stderr' in lg:
                    if type(lg['stderr']) is list:
                        lgerr = '\n'.join(lg['stderr'])
                    else:
                        lgerr = lg['stderr']
                    if '[Errno' in lgerr:
                        try:
                            data['exit_value'] = int(lgerr.split("[Errno ")[1].split("]")[0])
                        except:
                            data['exit_value'] = status
                    else:
                        data['exit_value'] = status
                else:
                    data['exit_value'] = status

            # Optional
            try:
                data['duration'] = trun['elapsed_secs']
            except:
                pass

            # data['exit_signal'] = None

            # data['resource_manager'] = None
            # data['parameters'] = None
            # data['network'] = None

            # data['latency_bandwidth'] = None
            # data['message_size'] = None
            # data['latency_min'] = None
            # data['latency_avg'] = None
            # data['latency_max'] = None
            # data['bandwidth_min'] = None
            # data['bandwidth_avg'] = None
            # data['bandwidth_max'] = None

            # data['description'] = None
            data['description'] = self._extract_param(logger, 'MTTDefaults', 'description')
            # data['environment'] = None
            environment = {}
            for lgentry in logger.getLog(None):
                if 'environ' in lgentry:
                    environment.update(lgentry['environ'])
            data['environment'] = "\n".join([str(k) + "=" + str(v) for k,v in list(environment.items())])


            # BIOS table
            bios = {}
            for lgentry in logger.getLog(None):
                if 'bios' in lgentry:
                    bios.update(lgentry['bios'])
            try:
                data['bios_nodelist'] = bios['nodelist']
                data['bios_params'] = bios['params']
                data['bios_values'] = bios['values']
            except KeyError:
                pass

            # Firmware table (TODO: may want to grab whole cfg file)
            firmware = {}
            for lgentry in logger.getLog(None):
                if 'firmware' in lgentry:
                    firmware.update(lgentry['firmware'])
            try:
                data['flashupdt_cfg'] = firmware['flashupdt_cfg']
                data['firmware_nodelist'] = firmware['nodelist']
            except KeyError:
                pass

            # Provision table
            provisioning = {}
            for lgentry in logger.getLog(None):
                if 'provisioning' in lgentry:
                    provisioning.update(lgentry['provisioning'])
            try:
                data['targets'] = provisioning['target']
                data['image'] = provisioning['image']
                data['controllers'] = provisioning['controller']
                data['bootstrap'] = provisioning['bootstrap']
            except KeyError:
                pass

            # Harasser table
            harasser = {}
            for lgentry in logger.getLog(None):
                if 'harasser' in lgentry:
                    harasser.update(lgentry['harasser'])
            try:
                data['harasser_seed'] = harasser['seed']
                data['inject_script'] = harasser['inject_script']
                data['cleanup_script'] = harasser['cleanup_script']
                data['check_script'] = harasser['check_script']
            except KeyError:
                pass


            try:
                if options['merge_stdout_stderr']:
                    data['merge_stdout_stderr'] = 1
                else:
                    data['merge_stdout_stderr'] = 0
            except KeyError:
                data['merge_stdout_stderr'] = None

            try:
                data['result_stdout'] = '\n'.join(trun['stdout'] if trun['stdout'] is not None else "")
            except KeyError:
                data['result_stdout'] = None

            try:
                if type(trun['stderr']) is list:
                    result_stderr_str = '\n'.join(trun['stderr'] if trun['stderr'] is not None else "")
                    data['result_stderr'] = result_stderr_str.replace("\x00", "\uFFFD")
                else:
                    result_stderr_str = (trun['stderr'] if trun['stderr'] is not None else "")
                    data['result_stderr'] = result_stderr_str.replace("\x00", "\uFFFD")
            except KeyError:
                data['result_stderr'] = None

            #
            # Submit
            #
            payload = {}
            payload['metadata'] = metadata
            payload['data'] = [data]

            data = self._submit_json_data(payload, s, url, httpauth)
            if data is None:
                return None
            if data['status'] != 0:
                return None

        return True

    def _submit_test_build(self, logger, lg, metadata, s, url, testDef, httpauth=None):
        try:
            if self.cmds['debug_screen']:
                print("----------------- Test Build (%s) " % (lg['section']))
                pp = pprint.PrettyPrinter(indent=4)
                pp.pprint(lg)
        except:
            pass

        # Find 'middleware' MiddlewareBuild (MPI Install)
        fullLog = logger.getLog(None)
        for lg_b in fullLog:
            # Find sections prefixed with 'MiddlewareBuild'
            if re.match("MiddlewareBuild", lg_b['section']):
                install_info = self._submit_install(logger, lg_b, metadata, s, url, testDef,  httpauth)

        if install_info is None:
            return None

        # get the options used to do the run
        try:
            options = lg['options']
        except KeyError:
            return None

        #
        # Prepare to submit
        # JJH Todo fill these fields in
        #
        data = {}
        metadata['phase'] = 'Test Build'

        # For now assume that we only had one mpi_install submitted
        data['mpi_install_id'] = install_info['mpi_install_id']

        try:
            data['compiler_name'] = lg['compiler']['compiler']
#            data['compiler_version'] = "\n".join(lg['compiler']['version'])
            data['compiler_version'] = lg['compiler']['version']
        except KeyError:
            full_log = logger.getLog(None)
            for entry in full_log:
                if 'compiler' in entry:
                    data['compiler_name'] = entry['compiler']['compiler']
#                    data['compiler_version'] = "\n".join(entry['compiler']['version'])
                    data['compiler_version'] = entry['compiler']['version']
                    break
            else:
                data['compiler_name'] = None
                data['compiler_version'] = None

        data['suite_name'] = lg['section']

        # For now just mark the time when submitted
        data['start_timestamp'] = datetime.utcnow().strftime("%c")

        try:
            status = lg['status']
        except KeyError:
            status = -1
        if status == 0:
            data['result_message'] = "Success"
            data['test_result'] = testDef.MTT_TEST_PASSED
            data['exit_value'] = 0
        elif status == 1:
            data['result_message'] = "Failed"
            data['test_result'] = testDef.MTT_TEST_FAILED
            if 'stderr' in lg:
                # the log should be a list, but it is possible
                # that it got joined into a single string
                # somewhere along the way - so handle both
                # cases here
                if type(lg['stderr']) is list:
                    lgerr = '\n'.join(lg['stderr'])
                else:
                    lgerr = lg['stderr']
                if '[Errno' in lgerr:
                    try:
                        data['exit_value'] = int(lgerr.split("[Errno ")[1].split("]")[0])
                    except:
                        data['exit_value'] = -1
                else:
                    data['exit_value'] = -1
            else:
                data['exit_value'] = -1
        else:
            data['result_message'] = "Failed"
            data['test_result'] = testDef.MTT_TEST_FAILED
            if 'stderr' in lg:
                # the log should be a list, but it is possible
                # that it got joined into a single string
                # somewhere along the way - so handle both
                # cases here
                if type(lg['stderr']) is list:
                    lgerr = '\n'.join(lg['stderr'])
                else:
                    lgerr = lg['stderr']
                if '[Errno' in lgerr:
                    try:
                        data['exit_value'] = int(lgerr.split("[Errno ")[1].split("]")[0])
                    except:
                        data['exit_value'] = -1
                else:
                    data['exit_value'] = -1
            else:
                data['exit_value'] = -1

        # Optional
        #data['duration'] = None

        #data['exit_signal'] = None
        #data['description'] = None
        data['description'] = self._extract_param(logger, 'MTTDefaults', 'description')
        #data['environment'] = None
        environment = {}
        for lgentry in logger.getLog(None):
            if 'environ' in lgentry:
                environment.update(lgentry['environ'])
        data['environment'] = "\n".join([str(k) + "=" + str(v) for k,v in list(environment.items())])

        try:
            if options['merge_stdout_stderr']:
                data['merge_stdout_stderr'] = 1
            else:
                data['merge_stdout_stderr'] = 0
        except KeyError:
            data['merge_stdout_stderr'] = None

        try:
            data['result_stdout'] = '\n'.join(lg['stdout'])
        except KeyError:
            data['result_stdout'] = None

        try:
            if type(lg['stderr']) is list:
                data['result_stderr'] = '\n'.join(lg['stderr'])
            else:
                data['result_stderr'] = lg['stderr']
        except KeyError:
            data['result_stderr'] = None

        #
        # Submit
        #
        payload = {}
        payload['metadata'] = metadata
        payload['data'] = [data]

        data = self._submit_json_data(payload, s, url, httpauth)
        if data is None:
            return None
        if data['status'] != 0:
            return None

        # Extract ID
        return self._merge_dict( {'test_build_id':data['ids'][0]['test_build_id']},
                                 install_info)

    def _submit_install(self, logger, lg, metadata, s, url, testDef, httpauth=None):

        try:
            if self.cmds['debug_screen']:
                print("----------------- MPI Install (%s) " % (lg['section']))
                pp = pprint.PrettyPrinter(indent=4)
                pp.pprint(lg)
        except:
            pass

        # Find 'parent' MiddlewareGet (MPI Get) (not needed?)

        # get the options used to do the run
        # no options for MPI Install (?)
        # try:
        #     options = lg['options']
        # except KeyError:
        #     print "Error: Failed to get 'options'"
        #     return None
        options = None

        # get the system profile

        profile = logger.getLog('Profile:Installed')['profile']
        if profile is None:
            print("Error: Failed to get 'profile'")
            return None

        #
        # Prepare to submit
        # JJH Todo fill these fields in
        #
        data = {}
        metadata['phase'] = 'MPI Install'

        try:
            data['platform_hardware'] = "\n".join(profile['machineName'])
        except KeyError:
            data['platform_hardware'] = None

        try:
            data['platform_type'] = "\n".join(profile['processorType'])
        except KeyError:
            data['platform_type'] = None

        try:
            data['os_name'] = "\n".join(profile['kernelName'])
        except KeyError:
            data['os_name'] = None

        try:
            data['os_version'] = "\n".join(profile['kernelRelease'])
        except KeyError:
            data['os_version'] = None

        try:
            data['compiler_name'] = lg['compiler']['compiler']
#            data['compiler_version'] = "\n".join(lg['compiler']['version'])
            data['compiler_version'] = lg['compiler']['version']
        except KeyError:
            full_log = logger.getLog(None)
            for entry in full_log:
                if 'compiler' in entry:
                    data['compiler_name'] = entry['compiler']['compiler']
#                    data['compiler_version'] = "\n".join(entry['compiler']['version'])
                    data['compiler_version'] = entry['compiler']['version']
                    break
            else:
                data['compiler_name'] = None
                data['compiler_version'] = None

        try:
            data['mpi_name'] = lg['mpi_info']['name']
            data['mpi_version'] = lg['mpi_info']['version']
        except KeyError:
            full_log = logger.getLog(None)
            for entry in full_log:
                if 'mpi_info' in entry:
                    data['mpi_name'] = entry['mpi_info']['name']
                    data['mpi_version'] = entry['mpi_info']['version']
                    break
            else:
                data['mpi_name'] = 'Undef'
                data['mpi_version'] = 'Undef'

        try:
            data['configure_arguments'] = logger.getLog(lg['middleware'])['configure_options']
        except (KeyError, TypeError):
            data['configure_arguments'] = None

        # For now just mark the time when submitted
        data['start_timestamp'] = datetime.utcnow().strftime("%c")

        try:
            status = lg['status']
        except KeyError:
            status = -1
        if status == 0:
            data['result_message'] = "Success"
            data['test_result'] = testDef.MTT_TEST_PASSED
            data['exit_value'] = 0
        elif status == 1:
            data['result_message'] = "Failed"
            data['test_result'] = testDef.MTT_TEST_FAILED
            if 'stderr' in lg:
                # the log should be a list, but it is possible
                # that it got joined into a single string
                # somewhere along the way - so handle both
                # cases here
                if type(lg['stderr']) is list:
                    lgerr = '\n'.join(lg['stderr'])
                else:
                    lgerr = lg['stderr']
                if '[Errno' in lgerr:
                    try:
                        data['exit_value'] = int(lgerr.split("[Errno ")[1].split("]")[0])
                    except:
                        data['exit_value'] = -1
                else:
                    data['exit_value'] = -1
            else:
                data['exit_value'] = -1
        else:
            data['result_message'] = "Failed"
            data['test_result'] = testDef.MTT_TEST_FAILED
            if 'stderr' in lg:
                # the log should be a list, but it is possible
                # that it got joined into a single string
                # somewhere along the way - so handle both
                # cases here
                if type(lg['stderr']) is list:
                    lgerr = '\n'.join(lg['stderr'])
                else:
                    lgerr = lg['stderr']
                if '[Errno' in lgerr:
                    try:
                        data['exit_value'] = int(lgerr.split("[Errno ")[1].split("]")[0])
                    except:
                        data['exit_value'] = -1
                else:
                    data['exit_value'] = -1
            else:
                data['exit_value'] = -1

        # Optional
        # data['duration'] = None

        # data['vpath_mode'] = None
        # data['bitness'] = None
        # data['endian'] = None

        #data['exit_signal'] = None
        #data['description'] = None
        data['description'] = self._extract_param(logger, 'MTTDefaults', 'description')
        #data['environment'] = None
        environment = {}
        for lgentry in logger.getLog(None):
            if 'environ' in lgentry:
                environment.update(lgentry['environ'])
        data['environment'] = "\n".join([str(k) + "=" + str(v) for k,v in list(environment.items())])

        try:
            if options is not None and options['merge_stdout_stderr']:
                data['merge_stdout_stderr'] = 1
            else:
                data['merge_stdout_stderr'] = 0
        except KeyError:
            data['merge_stdout_stderr'] = None

        try:
            data['result_stdout'] = '\n'.join(lg['stdout'])
        except KeyError:
            data['result_stdout'] = None

        try:
            if type(lg['stderr']) is list:
                data['result_stderr'] = '\n'.join(lg['stderr'])
            else:
                data['result_stderr'] = lg['stderr']
        except KeyError:
            data['result_stderr'] = None

        #
        # Submit
        #
        payload = {}
        payload['metadata'] = metadata
        payload['data'] = [data]

        data = self._submit_json_data(payload, s, url, httpauth)
        if data is None:
            return None
        if data['status'] != 0:
            return None

        # Extract ID
        return {'mpi_install_id':data['ids'][0]['mpi_install_id']}

    def _submit_json_data(self, payload, s, url, httpauth=None):
        headers = {}
        headers['content-type'] = 'application/json'

        try:
            if self.cmds['debug_screen']:
                print("<<<<<<<---------------- Payload (Start) -------------------------->>>>>>")
                print(json.dumps(payload, sort_keys=True, indent=4, separators=(',',': ')))
                print("<<<<<<<---------------- Payload (End  ) -------------------------->>>>>>")
                if self.cmds['dryrun']:
                    return None
        except:
            pass

        r = s.post(url,
                   data=json.dumps(payload),
                   headers=headers,
                   auth=httpauth,
                   verify=False)

        try:
            if self.cmds['debug_screen']:
                print("<<<<<<<---------------- Response -------------------------->>>>>>")
                print("Result: %d: %s" % (r.status_code, r.headers['content-type']))
                print(r.headers)
                print(r.reason)
                print("<<<<<<<---------------- Raw Output (Start) ---------------->>>>>>")
                print(r.text)
                print("<<<<<<<---------------- Raw Output (End  ) ---------------->>>>>>")
        except:
            pass

        if r.status_code != 200:
            return None

        return r.json()

    def _extract_param(self, logger, section, parameter):
        found = logger.getLog(section)
        if found is None:
            print("_extract_param: Section (%s) Not Found! [param=%s]" % (section, parameter))
            return None

        try:
            params = found['parameters']
        except KeyError:
            print("_extract_param: Section (%s) did not contain a parameters entry! [param=%s]" % (section, parameter))
            return None
        for p in params:
            if p[0] == parameter:
                return p[1]

    def _get_client_serial(self, session, url, httpauth=None):
        # Strip any trailing slash so a configured url ending in '/' does
        # not produce '//serial', which routes to Root with no path atom
        # and trips the server's "Missing parameters: cmd" 404.
        url = url.rstrip("/") + "/serial"

        headers = {}
        headers['content-type'] = 'application/json'

        payload = {}
        payload['serial'] = 'serial'

        data = self._submit_json_data(payload, session, url, httpauth)
        if data is None:
            return -1

        if data['status'] != 0:
            return -2

        return data['client_serial']
