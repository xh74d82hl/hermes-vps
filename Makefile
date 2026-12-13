.PHONY: help verify

help:
	@echo "Targets:"
	@echo "  make verify   compare installed files with this repo (sudo; exit 1 on drift)"

verify:
	@sudo bash scripts/verify-deploy.sh
