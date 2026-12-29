# Contributing

Issues and pull requests are welcome.

## Before you open a pull request

```bash
python3 -m unittest discover -s surface/api/tests
python3 -m unittest discover -s runners/tests
(cd surface/ui && npm ci && npm run build)
```

Keep changes small and focused, and add a test for behaviour you change.

## Never commit

API keys, tokens, `.env` files, real host names or IP addresses, personal data,
or content from your own projects. Use the fictional example projects instead.

## Licence

This project is licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE).
By contributing you agree that your contribution is licensed under the same terms
and that the maintainer may also offer it under other licences, including
commercial ones.
