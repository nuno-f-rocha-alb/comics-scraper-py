Iteration 1/4 · PASS

# atomic-comic-write — gate record (2026-12-26)

- Docker `pytest -q`: 327 passed, 1 skipped.
- New tests against `main`: 11 of 16 fail (2 of them only because `write_cix` does not exist there).
- `/code-review medium`: no `important` findings. Accepted nits: `.rewrite-*` left by a hard kill; one extra full copy per
  write; a symlinked comic becomes a regular file.
- Pre-existing, not changed: comics already at mode 0600; `install_to_library` `.tmp` on a failed move; retag counts a
  failed write as tagged; MetronInfo replace drops the zip comment.
- Not verified: the real NFS/mergerfs volume.
