FROM python:3.12-slim

# Prevent Python from writing .pyc files and enable unbuffered console logs
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DOCKER_CONTAINER=true

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy core analyzer engine, rules, and visualizers
COPY models.py parser.py graph_builder.py main.py visualize.py visualize_all_manifests.py ./
COPY rules/ ./rules/

# Create default mount directories for user manifests and output reports
RUN mkdir -p /app/setup_helm/single_manifest /app/output

# Default entrypoint analyzes mounted manifests and writes reports to /app/output
ENTRYPOINT ["python", "main.py"]
CMD ["/app/setup_helm/single_manifest"]