# Vendored Unicorn

`unicorn-engine-sys-2.1.5` is the crates.io release with SHA-256
`685282714d35a6fbfed0ae14d81bb11c91838bc7a165cac778321679a7bb91d8`.
The ARM64 translator includes `benchmarks/jq/experiments/unicorn-inline-count.patch`.
Cargo uses this local copy so ordinary locked builds include the experimental
instruction-count optimization. The upstream license files are retained in
that directory. Re-evaluate the patch and its correctness on dependency updates.
