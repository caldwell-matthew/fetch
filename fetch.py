#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Fetch.py
#   Created By  : Matthew Caldwell
#   Description : Script to 'fetch' and 'throw' Datadog tests

import copy, json, os, re, certifi
from datetime import datetime
from dotenv import load_dotenv
from datadog_api_client import ApiClient
from datadog_api_client.exceptions import NotFoundException
from datadog_api_client.v1 import Configuration
from datadog_api_client.v1.api.authentication_api import AuthenticationApi
from datadog_api_client.v1.api.synthetics_api import SyntheticsApi
from datadog_api_client.v1.model.synthetics_delete_tests_payload import SyntheticsDeleteTestsPayload

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Config/Setup (See README for instructions)
# Paths are anchored to this file, not to wherever it is run from.
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(ROOT_DIR, ".env"))  # before Configuration(), which reads DD_SITE itself
configuration = Configuration(ssl_ca_cert=certifi.where())
configuration.api_key["apiKeyAuth"] = os.environ.get("DD_API_KEY", "")
configuration.api_key["appKeyAuth"] = os.environ.get("DD_APP_KEY", "")

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Directory Setup
MAIN_DIR = os.path.join(ROOT_DIR, "dd_tests") + "/"
BACKUP_DIR = os.path.join(ROOT_DIR, "dd_tests_backup") + "/"
os.makedirs(MAIN_DIR, exist_ok=True)
os.makedirs(BACKUP_DIR, exist_ok=True)

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Validate API
#   Confirm that the Datadog API key works. Returns True; a bad key raises ForbiddenException
def validate_api():
    with ApiClient(configuration) as api_client:
        AuthenticationApi(api_client).validate()
    print("Datadog API Working...")
    return True

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# JSON Processing and Extracting 
# shortcut: files are named by test name, and Datadog allows duplicate names, so duplicates
# overwrite each other. Use backup_all.py, which names files by public_id, for a complete backup.
def process_to_json(data, file_name, dir=MAIN_DIR):
    file_path = os.path.join(dir, file_name)
    # The API client returns datetime objects for created_at/modified_at, which json
    # cannot serialize on its own. Emit them as ISO strings to match the stored format.
    def encode(obj):
        return obj.isoformat() if isinstance(obj, datetime) else str(obj)
    # Serialize BEFORE opening the file. open(...,"w") truncates immediately, so a
    # failure inside dumps() would otherwise wipe the existing test file.
    payload = json.dumps(data, indent=4, default=encode)
    with open(file_path, "w") as file:
        file.write(payload)

def extract_json(file_name, dir=MAIN_DIR):
    file_path = os.path.join(dir, file_name + ".json")
    with open(file_path, 'r') as file:
        return json.load(file)["details"]

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Download one browser test into a directory ("/" cannot be in a file name)
def file_name_of(test_name):
    return test_name.replace("/", "_")

def save_test(API, public_id, dir):
    details = API.get_browser_test(public_id).to_dict()
    process_to_json({"test_name": details["name"], "details": details}, file_name_of(details["name"]) + ".json", dir)
    print("Caught: " + details["name"])

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Fetch Datadog browser tests and convert into JSON
#   fetch() can be of type "full", "quick", or "single" (if given a testname)
#   Returns False if a test failed to download, or if the "single" test does not exist
def fetch(type="full", t_name="_", dir=MAIN_DIR):
    with ApiClient(configuration) as api_client:
        API = SyntheticsApi(api_client)

        # Get all existing browser tests on Datadog. Other types have no steps: see backup_all.py
        tests = [test for test in API.list_tests().to_dict()["tests"] if test["type"] == "browser"]

        # Only fetch/process new tests that do not exist
        if type == "quick":
            existing_files = [file[:-5] for file in os.listdir(dir)]
            tests = [test for test in tests if file_name_of(test["name"]) not in existing_files]
        # Only fetch one specific test by name
        elif type == "single":
            tests = [test for test in tests if test["name"] == t_name]
            if not tests:
                print("ERROR. No browser test is named " + t_name)
                return False

        print("\nFetching tests...")
        failed = []
        for test in tests:
            try:
                save_test(API, test["public_id"], dir)
            except Exception as e:
                failed.append(test["name"])
                print("ERROR. Could not fetch " + test["name"])
                print(e)

    print("\n~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~")
    print(f"Completed {type} fetch of {len(tests) - len(failed)} of {len(tests)} tests.")
    if failed:
        print("FAILED: " + ", ".join(failed))
    print("~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~\n")
    return not failed

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Update a test on Datadog, or create it if it is not there. Returns its public_id
#   Only "not found" may create: any other error (rate limit, bad data...) would make a duplicate
FIELDS = ("name", "config", "message", "options", "type", "locations", "steps", "tags")

def upload(API, data):
    body = {field: data[field] for field in FIELDS if field in data}
    if data.get("public_id"):
        try:
            API.update_browser_test(data["public_id"], body)
            print(data["name"] + " modified!")
            return data["public_id"]
        except NotFoundException:
            pass
    if "status" in data:
        body["status"] = data["status"]  # a paused test must not come back running
    public_id = API.create_synthetics_browser_test(body).to_dict()["public_id"]
    print(data["name"] + " created!")
    return public_id

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Throw (edit or create) a Datadog test from JSON, then fetch it
#   If the upload fails it raises, and the local file is left as it was
def throw(t_file, dir=MAIN_DIR):
    data = extract_json(t_file, dir)
    print("\nThrowing " + t_file + "...")
    with ApiClient(configuration) as api_client:
        API = SyntheticsApi(api_client)
        save_test(API, upload(API, data), dir)
    return True

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Bulk traversal/edit of every JSON file in a directory. Only throws the tests that the edit changed
def traversal_edit(edit_type="", dir=MAIN_DIR):
    for file in os.listdir(dir):
        file_name, ext = os.path.splitext(file)
        if ext != ".json":
            continue
        with open(os.path.join(dir, file), 'r') as f:
            original = json.load(f)
        data = copy.deepcopy(original)
        edit(data, edit_type)
        if data == original:
            continue
        process_to_json(data, file, dir)
        try:
            throw(file_name, dir)
        except Exception:
            process_to_json(original, file, dir)  # or the next run would see no change, and skip it
            raise

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Edit content within a JSON file, edit type varies
def edit(data, type):
    # Xpath Edit (CHANGE AS NEEDED)
    #   Rewrites XPATH locators, e.g. //a[@data-tip="Home"] -> //a[@data-tooltip-content="Home"]
    if type == "xpath":

        # Placeholder - Comment this out when ready to use
        print("No XPATH modification set...")
        return

        for step in data["details"]["steps"]:
            if "params" in step and "element" in step["params"] and "userLocator" in step["params"]["element"]:
                for USL in step["params"]["element"]["userLocator"]["values"]:
                    if USL["type"] == "xpath":
                        USL["value"] = re.sub(r'@data-tip\b', '@data-tooltip-content', USL["value"])

    # Step Edit (CHANGE AS NEEDED)
    #   Adds a new parameter, element, xpath, or otherwise modifies something within a test step
    #   If you just need an existing XPATH changed and nothing else, see edit("xpath")
    if type == "steps":

        # Placeholder - Comment this out when ready to use
        print("No Step modification set...")
        return

        for step in data["details"]["steps"]:
            html = step.get("params", {}).get("element", {}).get("targetOuterHTML", "")
            if 'data-testid="submit"' in html:
                step["params"]["element"]["userLocator"] = {
                    "values": [{"type": "xpath", "value": '//button[@data-testid="submit"]'}],
                    "failTestOnCannotLocate": True
                }

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Rebuild all browser tests on Datadog from a directory of backup_all.py or fetch() files
#   Subtests go first, so that each parent can be pointed at its subtests' new ids.
#   Tests that still exist are set back to the backup. Safe to run again after a failure:
#   .restored_ids remembers which tests were already created.
def full_restore(dir=MAIN_DIR):
    print("Beginning full restore...")
    tests = {}
    for file in os.listdir(dir):
        if file.endswith(".json"):
            with open(os.path.join(dir, file), 'r') as f:
                data = json.load(f)
            details = data.get("details", data)  # backup_all.py files have no "details"
            if "public_id" in details:           # not its index.json
                tests[details["public_id"]] = details

    ids_path = os.path.join(dir, ".restored_ids")
    new_ids = {}
    if os.path.exists(ids_path):
        with open(ids_path, 'r') as f:
            new_ids = json.load(f)
    done, failed = set(), []

    with ApiClient(configuration) as api_client:
        API = SyntheticsApi(api_client)

        def restore(old_id):
            if old_id not in done:
                details = tests[old_id]
                for step in details["steps"]:
                    if step["type"] == "playSubTest" and step["params"]["subtestPublicId"] in tests:
                        step["params"]["subtestPublicId"] = restore(step["params"]["subtestPublicId"])
                new_ids[old_id] = upload(API, {**details, "public_id": new_ids.get(old_id, old_id)})
                done.add(old_id)
                with open(ids_path, "w") as f:
                    json.dump(new_ids, f)
            return new_ids[old_id]

        for old_id, details in tests.items():
            if details["type"] != "browser":
                failed.append(details["name"] + " (not a browser test: restore it by hand)")
                continue
            try:
                restore(old_id)
            except Exception as e:
                failed.append(f"{details['name']} ({e})")

    print(f"\nRestored {len(done)} of {len(tests)} tests. Run fetch() to download them with their new ids.")
    if failed:
        print("NOT RESTORED:\n  " + "\n  ".join(failed))
    return not failed

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Delete tests
def delete(t_file, dir):
    print("\nDeleting tests...")
    data = extract_json(t_file, dir)
    with ApiClient(configuration) as api_client:
        API = SyntheticsApi(api_client)
    delete_me = SyntheticsDeleteTestsPayload(public_ids=[data["public_id"]]) 
    try:
        API.delete_tests(delete_me)
        os.remove(os.path.join(dir + "/", t_file + ".json"))
        print(data["name"] + " deleted.")
        print(f"Related JSON file '{t_file}' deleted from " + dir)
        return True
    except Exception as e:
        print("ERROR. Check if test " + t_file + " is being used by a parent or if exists")
        print(os.path.join(dir + "/", t_file + ".json"))
        print(e)
        return False

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Delete all tests and related JSON files in a directory (with/without a regex)    
#   WARNING: INVOKE WITH EXTREME CAUTION!!!
def nuke(dir, regex=r'^COPY_.*$'):
    print("\n~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~")
    print("Preparing to delete all related tests/files in " + dir + " ...")
    print("REGEX pattern is currently set to : '" + regex + "' ...")
    print("~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~\n")
    big_red_button = input("Are you absolutely sure? This cannot be undone. (Y/N): ")
    if big_red_button.upper() == "Y":
        print("Here we go...")
        for file in os.listdir(dir):
            f_name, ext = os.path.splitext(file)
            if re.match(regex, f_name):
                delete(f_name, dir)
    else: 
        print("Aborting...")
        return

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
# Main
def main():
    if validate_api():
        fetch("single", "TEST_TEST", MAIN_DIR)
        # do something else...
        
if __name__ == "__main__":
    main()
