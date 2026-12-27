# Adler registry notices

The Adler code is distributed under the [MIT license](LICENSE).
The `adler-core` crate ships two data files that are embedded in Adler
binaries. Paths below are relative to that crate. The other source
crates include these notices for reference.

## Base registry

Adler adapts and combines two sources in `data/sites.json`. Changes
include schema conversion, merging duplicate entries and manual edits.
The MIT permission notice and warranty disclaimer in [LICENSE](LICENSE)
apply to both sources, with the following copyright notices.

- [Sherlock](https://github.com/sherlock-project/sherlock) —
  [MIT](https://github.com/sherlock-project/sherlock/blob/master/LICENSE).
  Copyright (c) 2019 Sherlock Project
- [Maigret](https://github.com/soxoj/maigret) —
  [MIT](https://github.com/soxoj/maigret/blob/main/LICENSE).
  Copyright (c) 2020-2026 Soxoj

## Supplementary registry

`data/sites_wmn.json` is adapted from
[WhatsMyName](https://github.com/WebBreacher/WhatsMyName/blob/main/wmn-data.json).
[Copyright (C) 2015-2026 Micah Hoffman](https://github.com/WebBreacher/WhatsMyName/blob/main/LICENSE.md).
Adler selected a subset of entries, converted them to its registry
schema and edited entries locally.

This data is distributed under
[Creative Commons Attribution-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-sa/4.0/).
The full terms, including attribution, ShareAlike and disclaimer of
warranties, are in [LICENSE-CC-BY-SA-4.0](LICENSE-CC-BY-SA-4.0).
Retain the attribution and identify further changes when sharing the data.
