# Adding a slurper

Here are instructions for how to add a slurper.

- `<short_name>` length is less than or equal to 4
- If anything is unclear, always ask

## Tasks
- Create file `web/slurper/source_<recognisable_name>.py`
    - add slurper class `<short-name>Slurper` with `save_items`
    - add module-level instance `<short-name>_SLURPER = <short-name>Slurper()`
- Add the source to class `Source` in `web/concepts/models.py`
    -   ```
            <RECOGNISABLE_NAME> = "<short_name>", "<long_name>"
        ```
    - in `key` add the source to `SOURCES`
        ```
                Item.Source.<RECOGNISABLE_NAME>
        ```
- Create `web/slurper/management/commands/import_<recognisable_name>.py` and `web/slurper/management/commands/clear_<recognisable_name>.py` and add appropriate code
- Add appropriate calls into `web/web/management/commands/rebuild_db.py`
- Add targets `import-<recognisable-name>` and `clear-<recognisable-name>` to `Makefile`
- Call `make create-migrations`
- Make a basic test
- In `web/concepts/views.py`, add the source to `number_of_links` in `home`
- Add the source to `web/concepts/templates/index.html`
- Call `make fix-files`
