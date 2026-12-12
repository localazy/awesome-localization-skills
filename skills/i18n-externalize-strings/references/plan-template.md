# i18n-plan.md template

```markdown
# i18n plan

- Library: <name and version, how detected>
- Call shape: <t('key', { name }) | $t(...) | ...>
- Source catalog(s): <paths>   Source language: <code>
- Key convention: <namespace.element.slug | project's own>   Separator: <. | _>
- Layout: <one file | file per namespace> (matches localazy.json pattern: <yes | no | n/a>)
- Placeholder style: <{name} | {{name}}>

## Checklist (one component per step, one commit per step)
- [ ] src/components/LoginForm.vue  - 6 strings, 1 reuse (common.cancel)
- [ ] ...

## Skipped on purpose
- src/Debug.tsx:12  log message, not user-facing

## Questions for the owner
- (only if needed, one at a time)
```

Rules: show the plan before editing; update the checklist as steps finish; one writer per catalog.
