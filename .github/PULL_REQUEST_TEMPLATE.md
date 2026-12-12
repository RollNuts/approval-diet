## What changed

<!-- One concern per PR. -->

## Approval behavior

- Risk level touched: `auto` / `batch` / `ask` / `deny` / none
- Can this change silently lower a risk floor? Explain why not.

## Test evidence

```console
python -m unittest discover -s tests -v
```

<!-- Paste the result summary. New behavior needs a test, including
     invalid input and attempted authorization reuse where relevant. -->

## Safety checklist

- [ ] Synthetic examples only — no credentials, personal information,
      private proposals, or real approval databases
- [ ] No new runtime dependencies (standard library only)
- [ ] No network calls or telemetry added to the core package
