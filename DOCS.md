# Documentation

## Basic Usage / Tips

- The very first thing you shoud do is download all Datadog tests and make a backup of your test files.
- Afterwards, modify the `main()` function to reference whichever function you wish to run.

```
def main():
  if validate_api():
    fetch()
    # do something else...
```

- Start small. Don't try and modify every single one of your tests at once.
- Just try modifying one to see if you are doing what you want to do.

## WARNING

- **Backup. Your. Files.**
- I am not responsible for any losses, damages, or issues that may arise with the useage of this program.
- Please backup your tests so that you can make a `full_restore()` if the worst happens.
- I have deleted all of my tests many times due to misusing my own program.
- The very first thing you should do is run `backup_all.py` to make a **backup**, as soon as possible.

## Function Guide

### `validate_api()`

- Checks if Datadog's API key is valid. Stops with an error if it is not.

### `process_to_json()`

- Converts online test data into raw JSON format.

### `extract_json()`

- Reads raw JSON test data from a directory.

### `fetch()`

- 'Fetches' (or downloads) browser tests from Datadog and converts them into JSON. Other test types are skipped.
- A `/` in a test's name becomes `_` in its file name.
- Returns `False` if a test could not be downloaded, or if the "single" test does not exist.
- Fetch types:
  - "full" : Fetch all existing tests from Datadog and update all files.
  - "quick" : Only fetch new tests that do not exist in directory.
  - "single" : Only fetch one test by name.

### `throw()`

- 'Throws' (or uploads) a test to Datadog: updates it, or creates it if Datadog does not have it.
- Then downloads it again, so the JSON file is up to date.
- If the upload fails it stops with an error, and your JSON file is left as it was.

### `traversal_edit()`

- Wrapper to traverse all files in a directory while performing an edit(). Only throws the tests that the edit changed.

### `edit()`

- Edits content within a JSON file based on the specified edit type. (Change/Modify/Add as needed)
- Editable fields within `test["details"]`:
  - "name"
  - "config"
  - "message"
  - "options"
  - "type"
  - "locations"
  - "steps"
  - "tags"
- Currently Existing Edit types (Add More!):
  - "xpath" : Converts and/or edits existing XPATH statements by REGEX
  - "steps" : Adds a new parameter, element, xpath, or otherwise modifies something within a test step. If you just need an existing XPATH changed and nothing else, use `edit("xpath")` instead.

### `full_restore()`

- Rebuilds all browser tests on Datadog from a JSON backup directory: a `backup_all.py` folder, or one that `fetch()` filled.
  For example: `full_restore("dd_tests_backup/2026-01-31_0900")`
- WARNING: a test that still exists on Datadog is set back to the backup.
- Creates subtests first and points their parents at the new ids, however deep they are nested.
- API and other non-browser tests are not restored. They are listed at the end.
- Safe to run again if it stops halfway: `.restored_ids` in the folder remembers what was already created.
- Run `fetch()` afterwards, because the tests it created have new ids.

### `delete()`

- Deletes a singular test file from a specified directory and Datadog.com.

### `nuke()`

- WARNING: INVOKE WITH EXTREME CAUTION!!!
- Deletes ALL tests and related JSON files in a specified directory and on Datadog, optionally using a regex.
- Default regex targets files starting with "COPY\_".
- This should rarely need to be done, if ever...

## TESTING

- Make/clone three empty Datadog tests called: `TEST_TEST`, `TEST_TEST_LAYER1`, `TEST_TEST_LAYER2`.
- Create the following nested test structure as follows.

```
└── TEST_TEST (Main)
    └── TEST_TEST_LAYER1 (Subtest)
        └── TEST_TEST_LAYER2 (Sub-Subtest)
```

- Fetch `TEST_TEST` and use that for any testing you wish.
- The reason why this needs to be done is for testing `full_restore()` and regenerating test layers.
