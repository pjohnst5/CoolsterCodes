.DEFAULT_GOAL := dev

export MEDIA_BUCKET ?= coolstercodes-mediabucket-0xvhmujrya9n
export MEDIA_BASE_URL ?= https://coolstercodes.com
export AWS_REGION ?= us-east-2

.PHONY: dev
dev: export AWS_PROFILE ?= coolstercodes
dev:
	bash scripts/aws-login.sh
	$(MAKE) clean install
	scripts/dev.sh

.PHONY: check
check: tailwind lint test

.PHONY: tailwind
tailwind:
	scripts/tailwind.sh

.PHONY: article
article:
	scripts/article.sh

.PHONY: all
all: clean install test vet lint build

.PHONY: build
build:
	$(shell go env GOPATH)/bin/coolstercodes build

.PHONY: clean
clean:
	mkdir -p public/
	rm -f -r public/*

.PHONY: install
install:
	go install .

.PHONY: lint
lint:
	golangci-lint run

.PHONY: loop
loop:
	$(shell go env GOPATH)/bin/coolstercodes loop

.PHONY: test
test:
	go test -count=1 ./...

.PHONY: vet
vet:
	go vet ./...

.PHONY: images
images:
	scripts/images.sh

.PHONY: sync-media
sync-media:
	$(shell go env GOPATH)/bin/coolstercodes sync-media

.PHONY: watch-media
watch-media:
	$(shell go env GOPATH)/bin/coolstercodes sync-media --watch

.PHONY: check-aws
check-aws:
	node --test infra/aws/rewrite.test.cjs
	PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s scripts -p 'test_aws.py'
	bash -n scripts/deploy-aws.sh scripts/dev.sh scripts/aws-login.sh
	shellcheck scripts/deploy-aws.sh scripts/dev.sh scripts/aws-login.sh

.PHONY: deploy-aws
deploy-aws:
	bash scripts/deploy-aws.sh

.PHONY: aws-outputs
aws-outputs:
	python3 scripts/aws-infra.py outputs
