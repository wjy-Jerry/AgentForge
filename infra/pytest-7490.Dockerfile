ARG PYTHON_BASE
FROM ${PYTHON_BASE}
COPY pytest-7490-requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-cache-dir --no-deps -r /tmp/requirements.txt \
    && python -m pip check
ENV FORGE_PYTEST_SOURCE_VERSION=6.0.0
WORKDIR /workspace
