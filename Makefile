.PHONY: help verify test

help:
	@echo "Targets:"
	@echo "  make verify   compare installed files with this repo (sudo; exit 1 on drift)"
	@echo "                without make, as on the server: sudo bash scripts/verify-deploy.sh"
	@echo "  make test     check shell syntax and run the unit tests (no root, no server)"

verify:
	@sudo bash scripts/verify-deploy.sh

test:
	@for f in bootstrap.sh scripts/*.sh; do bash -n "$$f" || exit 1; done
	@python3 -m unittest discover -s tests
