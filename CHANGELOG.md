# Changelog

## Unreleased

- **Test runs now isolate their data and process lock.** Each test gets its own temporary aggregator
  folder and `FF_WEBSITE_CONTROLS`, so a running helper cannot change another test's result.
- **Release-name tests use the Sync checkout they are given.** The addon release tools no longer pass
  by loading a second copy of the naming rule from the repository beside it.
