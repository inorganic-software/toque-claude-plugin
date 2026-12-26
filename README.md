# toque-claude-plugin

Claude Code plugins by Inorganic, the makers of [toque.cc](https://toque.cc), the SMS platform for Spain.

The `toque` plugin will help you integrate toque.cc into your project and launch SMS campaigns from Claude Code.
It is under construction: this version installs but has no working skills yet.

## Checks

```
python3 -m unittest discover -s tests -t . -v
claude plugin validate --strict .
claude plugin validate --strict --profile directory plugins/toque
```
