<!--
Group 03
Arnav Bansal
Pranjal Dwivedi
James WANG
Fredrik Naesheim
Olav Mortveit
-->

# COMP90024 Team 03

This repository contains the source code and deployment files for the COMP90024 Assignment 2 cloud analytics project. The project studies Australian immigration related discussion by combining social media posts from Bluesky and Mastodon with official Australian migration datasets. The full system design, scenario reasoning, results, limitations, and evaluation are described in the project report under `docs`.

## Repository Structure

```text
README.md                         Project overview and usage notes
frontend/                         Jupyter notebook client and generated charts
backend/                          Backend source code, Fission functions, APIs, and data loaders
test/                             Automated tests and static Fission checks
database/                         Elasticsearch mappings and index creation scripts
data/                             Source and processed datasets committed for the project
docs/                             Report PDF and supporting documentation
llm/                              Notes on LLM usage, if included
agents/                           GitLab Kubernetes agent configuration
public/                           Generated static HTML frontend for GitLab Pages
```

## System Overview

The backend runs on Kubernetes using Fission. Fission functions harvest social media posts, enrich them with sentiment analysis, and expose read only APIs for the notebook frontend. Elasticsearch stores raw posts, sentiment output, and official migration datasets.

The main social media indices are:

```text
bluesky_posts
mastodon_posts
bluesky_posts_sentiment
mastodon_posts_sentiment
harvester_checkpoints
```

The official dataset indices are:

```text
abs_migration_arrivals
migration_settlement
```

The notebook in `frontend/analysis_and_visualization.ipynb` is the client. It calls Fission APIs, turns responses into Pandas DataFrames, and generates the charts used in the report. A scheduled GitLab pipeline can also execute the notebook and export a static HTML version to `public/index.html`.

## Main Components

### Frontend

`frontend/analysis_and_visualization.ipynb` contains three analysis sections:

1. Migration patterns in Australia using ABS overseas migrant arrivals data.
2. Migration settlement outcomes using official settlement outcome data.
3. Immigration sentiment comparison across Bluesky and Mastodon, with Australia and global scopes.

The notebook expects the Fission router to be available on:

```text
http://localhost:9090
```

During local demonstration this is normally done with:

```bash
kubectl port-forward -n fission svc/router 9090:80
```

### Backend

Backend code is under `backend/`.

Important files:

```text
backend/fission/functions/bluesky_harvester.py
backend/fission/functions/mastodon_harvester.py
backend/fission/functions/global_mastodon_harvester.py
backend/fission/functions/sentiment_enrich.py
backend/fission/functions/sentiment_analyze.py
backend/fission/functions/sentiment_api.py
backend/fission/functions/abs_migration_api.py
backend/fission/functions/migration_settlement_api.py
```

The Bluesky harvesters support rolling and historical modes. Rolling functions are scheduled. Historical functions are intended for manual backfill and use checkpoints in Elasticsearch.

The Mastodon harvesters run as rolling collectors. They collect from selected Australian servers and from `mastodon.social`.

The sentiment pipeline is split into two functions. `sentiment-enrich` scans source posts, claims work, sends text batches to `sentiment-analyze`, and writes sentiment documents. `sentiment-analyze` is stateless and uses VADER.

### Database

`database/` contains Elasticsearch mappings and index creation scripts. These files are used to create the social media indices with the expected schema.

```text
database/mappings/
database/index_creation_scripts/
```

The `data/` directory contains the datasets and processed files used by the official data analysis.

## Configuration and Secrets

Non secret runtime configuration is stored in Kubernetes ConfigMaps under:

```text
backend/fission/k8s/configmaps/
```

Sensitive values are not committed to the repository. They are expected to exist on the cluster in the Kubernetes Secret:

```text
shared-secrets
```

The secret should contain values such as:

```text
ES_USERNAME
ES_PASSWORD
BSKY_IDENTIFIER
BSKY_APP_PASSWORD
MASTODON_TOKEN_AUS_SOCIAL
MASTODON_TOKEN_MASTODON_AU
MASTODON_TOKEN_MASTODON_SOCIAL
```

The Fission functions read from `/secrets/default/shared-secrets` first and fall back to ConfigMaps where appropriate.

## Running Tests

Install the Python dependencies used by the tests:

```bash
pip install pytest requests requests-mock elasticsearch8
```

Run the static Fission checks:

```bash
bash test/run_fission_checks.sh
```

Run the Python tests:

```bash
pytest test -v
```

The CI pipeline runs these checks automatically.

## Deploying Fission Resources

The GitLab CI/CD pipeline deploys Fission resources when files under `backend/fission/` change. Manual deployment can also be done from the repository root on a machine with access to the cluster:

```bash
kubectl apply -f backend/fission/k8s/configmaps/
chmod +x backend/fission/functions/build-sentiment-analyze.sh
fission spec validate --specdir backend/fission/specs
fission spec apply --specdir backend/fission/specs --wait
```

Useful checks after deployment:

```bash
fission check
fission fn list
fission route list
fission timer list
```

## Running the Notebook Frontend

Port forward the Fission router:

```bash
kubectl port-forward -n fission svc/router 9090:80
```

Open and run:

```text
frontend/analysis_and_visualization.ipynb
```

The scheduled GitLab refresh pipeline also runs this notebook against the live cluster, refreshes the charts, and exports the notebook to:

```text
public/index.html
```

If GitLab Pages is enabled, this file is served as a read only frontend.

## Useful Elasticsearch Commands

Port forward Elasticsearch:

```bash
kubectl port-forward -n elastic svc/elasticsearch-es-http 9200:9200
```

Check indices:

```bash
curl -k -u "$ES_USER:$ES_PASSWORD" "https://127.0.0.1:9200/_cat/indices?v&s=index"
```

Count social media posts:

```bash
curl -k -u "$ES_USER:$ES_PASSWORD" "https://127.0.0.1:9200/bluesky_posts/_count?pretty"
curl -k -u "$ES_USER:$ES_PASSWORD" "https://127.0.0.1:9200/mastodon_posts/_count?pretty"
```

## CI/CD

The pipeline has stages for testing, validation, deployment, scheduled notebook refresh, and Pages publishing. Normal push pipelines run tests and deploy Fission changes when backend Fission files change. Scheduled pipelines run the notebook refresh and publish the generated HTML.

The scheduled refresh needs a GitLab CI/CD variable named:

```text
GITLAB_PUSH_TOKEN
```

The token must have permission to push refreshed notebook outputs back to the repository.

## Report

The report in `docs` is the main explanation of the system. It contains the scenario design, architecture diagram, harvesting design, REST API design, data pipeline, analysis results, limitations, testing, and deployment evidence.
