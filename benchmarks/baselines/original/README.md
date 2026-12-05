# Original Pthreads source snapshot

These five files are byte-for-byte copies from commit
`8a63ea591ac83d8a110c6e19f36e661370fd2ae5` in this repository.
`manifest.json` pins the commit and SHA-256 of each file. Retain the original
source license notices. This is the historical implementation, including its
Tab-state behavior; it is never patched to match the corrected implementation.

The external comparison runner verifies these hashes and rebuilds the snapshot
with the same compiler and release flags as the corrected implementation.
Keeping this small pinned source snapshot allows a clean source export without
Git history or old experiment directories to reproduce the baseline build.
