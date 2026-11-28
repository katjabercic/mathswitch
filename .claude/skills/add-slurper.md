# Adding slurper

Here are instructions how to add a slurper

- `<short_name>` length is less or equal to 4
- If anythintg is uncelar always ask

## Tasks
- Create file `web/slurper/source_<recognisable_name>.py`
    - add slurper class `<short-name>Slurper` with `save_item`
    - add module leve instance `<short-name>_SLURPER = <slurper-name>`
- Add the source to class Source in `web/concepts/models.py`
    -   ```
            <RECOGNISABLE_NAME> = "<short_name>", "<long_name>"
        ```
    - in `key` add source to `SOURCES`
        ```
                Item.Source.<RECOGNISABLE_NAME>
- Create `web/slurper/management/commands/import_<recognisable_name>.py` and `web/slurper/management/commands/clear_<recognisable_name>.py` and add appropriate code
- Add appropirate calls into `web/web/management/commands/rebuild_db.py`
- Add target `import-<recognisable-name>` and `clear-<recognisable-name>` to `Makefile`
- Call `make create-migrations`
- Make basic test
- To `web/concepts/views.py` add the source to number of links in `home`
- Add the source to `web/concepts/templates/index.html`
- Call `make fix-files`
