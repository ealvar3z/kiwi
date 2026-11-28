# Feature patches

Keep one Git patch per feature. Number patches in application order with four
digits, starting at `0001`. Use a short description in the filename, such as
`0001-add-receiver-search.patch`. Keep existing numbers stable and give each
new patch the next number.

From the repository root, export a feature commit as the next patch:

```sh
git format-patch -1 --start-number 1 --numbered -o patches <feature-commit>
```

Replace `1` with the next patch number and `<feature-commit>` with the commit
SHA. Keep the feature commit limited to the feature itself so the patch does
not include its own patch file.

To apply a series, start with a clean working tree at the commit the series
was based on:

```sh
git am patches/[0-9][0-9][0-9][0-9]-*.patch
```
