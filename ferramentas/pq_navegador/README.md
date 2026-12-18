# Browser v2 wallet library

`web/static/pq/ameixa-pq.min.js` is built from `ameixa_pq.mjs` and the exact package versions pinned in
`package-lock.json` (@noble/post-quantum 0.8.0, @noble/curves 2.5.0, @noble/hashes 2.5.0,
@scure/base 2.5.1, esbuild 0.25.12). The build is reproducible: anyone can rebuild it and compare the hash.

```
cd ferramentas/pq_navegador
npm ci --ignore-scripts
./node_modules/.bin/esbuild ameixa_pq.mjs --bundle --minify --format=iife --target=es2020 \
    --legal-comments=eof --charset=ascii --outfile=ameixa-pq.min.js
sha256sum ameixa-pq.min.js
```

Expected SHA-256: `f65f02e9279116427890b0763c3126a6d004a4ec31941fcd476d627ea53a6eba`.
The node serves the file only if it matches `web/static/pq/ameixa-pq.sha384`.

The same file also signs for addresses created before v2 (secp256k1), so the widget needs no other
library.

`testar_pacote.cjs` produces v2 transactions with the built file, for the Python rules to check.
