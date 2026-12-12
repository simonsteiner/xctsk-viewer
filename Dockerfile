FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/usr/local

# Install uv (pin the version for reproducible builds)
COPY --from=ghcr.io/astral-sh/uv:0.12.22 /uv /uvx /bin/

WORKDIR /app

# Install dependencies first (better layer caching), excluding dev tools
COPY pyproject.toml uv.lock ./
# Not --no-build: pyxctsk needs simplekml, which ships only an sdist.
# --frozen still installs every package, that sdist included, at its locked hash.
RUN uv sync --frozen --no-install-project --no-dev # NOSONAR

# Copy only what gunicorn serves, so nothing else in the build context
# (local env files, data dumps) ends up in the image.
COPY app ./app
COPY wsgi.py ./

# Serve as an unprivileged user. It needs a home for gunicorn's control
# socket; airspace uploads go to the system temp dir.
RUN useradd --system --create-home app
USER app

EXPOSE 8080

CMD ["gunicorn", "--bind", "0.0.0.0:8080", "wsgi:application"]
