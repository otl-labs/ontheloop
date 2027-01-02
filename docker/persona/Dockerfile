FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
ENV HOME=/tmp
COPY docker/persona/requirements-persona.txt /tmp/requirements-persona.txt
RUN --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi \
    && pip install --no-cache-dir --require-hashes --no-deps --only-binary :all: -r /tmp/requirements-persona.txt \
    && rm /tmp/requirements-persona.txt
COPY scripts/__init__.py /app/scripts/__init__.py
COPY scripts/run_persona.py /app/scripts/run_persona.py
COPY scripts/llm/__init__.py /app/scripts/llm/__init__.py
COPY scripts/llm/litellm_cold_start.py /app/scripts/llm/litellm_cold_start.py
COPY scripts/llm/litellm_transport.py /app/scripts/llm/litellm_transport.py
COPY scripts/llm/litellm_wire.py /app/scripts/llm/litellm_wire.py
COPY scripts/llm/tier_selection.py /app/scripts/llm/tier_selection.py
COPY scripts/settings/__init__.py /app/scripts/settings/__init__.py
COPY scripts/settings/loader.py /app/scripts/settings/loader.py
COPY scripts/settings/schema.py /app/scripts/settings/schema.py
COPY packages/ontheloop-py/src/ontheloop/__init__.py /app/packages/ontheloop-py/src/ontheloop/__init__.py
COPY packages/ontheloop-py/src/ontheloop/paths/ /app/packages/ontheloop-py/src/ontheloop/paths/
COPY src/__init__.py /app/src/__init__.py
COPY src/persona_backends/ /app/src/persona_backends/
COPY src/turn_capture/__init__.py /app/src/turn_capture/__init__.py
COPY src/turn_capture/litellm_usage.py /app/src/turn_capture/litellm_usage.py
COPY docs/contracts/personas/ /app/docs/contracts/personas/
COPY docs/contracts/inference-provider.yaml /app/docs/contracts/inference-provider.yaml
COPY docs/contracts/project-configuration.yaml /app/docs/contracts/project-configuration.yaml
COPY ontheloop/project.yaml /app/ontheloop/project.yaml
ENV PERSONA_HOST=1
USER 10001:10001
WORKDIR /app
ENTRYPOINT ["python", "-I", "/app/scripts/run_persona.py"]
LABEL org.opencontainers.image.source="https://github.com/otl-labs/ontheloop"
