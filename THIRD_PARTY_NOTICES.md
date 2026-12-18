# Third-party notices

Ameixa is licensed under the GNU General Public License v3.0 (see `LICENSE`).
It includes or uses the components below, each under its own license.

## Included in this repository

### Browser wallet library (`web/static/pq/ameixa-pq.min.js`)

Built from `ferramentas/pq_navegador/ameixa_pq.mjs` together with:

| Component | Version | License | Copyright |
|---|---|---|---|
| @noble/post-quantum | 0.8.0 | MIT | Copyright (c) 2024 Paul Miller (https://paulmillr.com) |
| @noble/curves | 2.5.0 | MIT | Copyright (c) 2022 Paul Miller (https://paulmillr.com) |
| @noble/hashes | 2.5.0 | MIT | Copyright (c) 2022 Paul Miller (https://paulmillr.com) |
| @scure/base | 2.5.1 | MIT | Copyright (c) 2022 Paul Miller (https://paulmillr.com) |

These are under the MIT License reproduced below.

MIT License:

```
Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and associated documentation files (the
"Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to permit
persons to whom the Software is furnished to do so, subject to the
following conditions:

The above copyright notice and this permission notice shall be included
in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN
NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE
USE OR OTHER DEALINGS IN THE SOFTWARE.
```

### Address encoding

`ledger/pq.py` implements bech32m as specified in BIP-350 (Pieter Wuille), whose reference code is
under the MIT License.

## Installed by `requirements.txt` (not included in this repository)

| Package | License |
|---|---|
| ecdsa | MIT |
| fastapi | MIT |
| starlette | BSD-3-Clause |
| uvicorn | BSD-3-Clause |
| Jinja2, MarkupSafe | BSD-3-Clause |
| pydantic, pydantic_core | MIT |
| requests | Apache-2.0 |
| urllib3 | MIT |
| cryptography | Apache-2.0 OR BSD-3-Clause |
| cffi | MIT-0 |
| pycparser | BSD-3-Clause |
