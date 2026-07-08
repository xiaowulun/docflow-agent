.PHONY: install dev run-api test lint clean

PYTHON := ./.venv/bin/python
PIP := $(PYTHON) -m pip
PYTEST := $(PYTHON) -m pytest
RUFF := ./.venv/bin/ruff
UVICORN := $(PYTHON) -m uvicorn
PORT ?= 8000

# 安装依赖
install:
	$(PIP) install -e .

# 安装开发依赖
dev:
	$(PIP) install -e ".[dev]"

# 启动 API 服务
run-api:
	$(UVICORN) apps.api.app.main:app --reload --port $(PORT)

# 运行测试
test:
	$(PYTEST)

# 代码检查
lint:
	$(RUFF) check .
	$(RUFF) format .

# 清理缓存
clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type f -name "*.pyc" -delete
	rm -rf .pytest_cache
	rm -rf .ruff_cache
