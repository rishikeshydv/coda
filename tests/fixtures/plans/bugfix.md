# Pagination bug

## Steps
1. Fix the off-by-one in `paginate()` in `src/pager.py`
2. Add a regression test `test_last_page_included` to `tests/test_pager.py`
3. Run `pytest tests/test_pager.py`
