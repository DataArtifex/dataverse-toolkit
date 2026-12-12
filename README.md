# dartfx-dataverse

[![Development Status](https://img.shields.io/badge/status-early%20release-orange.svg)](https://github.com/DataArtifex/dataverse-toolkit)
[![Documentation](https://img.shields.io/badge/docs-blue)](https://www.dataartifex.org/dataverse-toolkit/)
[![Ask DeepWiki](https://img.shields.io/badge/Ask%20DeepWiki-AI%20Docs-5C54E5)](https://deepwiki.com/DataArtifex/dataverse-toolkit)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![Package Status](https://img.shields.io/badge/PyPI-not%20published-lightgrey)](https://github.com/DataArtifex/dataverse-toolkit)
[![CI](https://github.com/DataArtifex/dataverse-toolkit/actions/workflows/test.yml/badge.svg)](https://github.com/DataArtifex/dataverse-toolkit/actions/workflows/test.yml)
[![Code style: Ruff](https://img.shields.io/badge/code%20style-ruff-261230.svg?logo=ruff&logoColor=D7FF64)](https://github.com/astral-sh/ruff)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE.txt)
[![Contributor Covenant](https://img.shields.io/badge/Contributor%20Covenant-2.1-4baaaa.svg)](CODE_OF_CONDUCT.md)

**A Python toolkit for interacting with Dataverse repositories**

> ⚠️ **Early Development**: This project is in its early development stages. Expect the unexpected and breaking changes. Feedback and contributions are much appreciated!

## Overview

`dartfx-dataverse` is a Python package that facilitates programmatic interactions with [Dataverse](https://dataverse.org/) server installations via their API. The package focuses on discovery and access rather than content management, making it ideal for researchers, data scientists, and developers who need to search and retrieve data from Dataverse repositories.

### Key Features

- 🔍 **Powerful Search**: Advanced search capabilities with filtering, faceting, and geographic queries
- 🌍 **Server Discovery**: Retrieve information about known Dataverse installations worldwide
- 📦 **Dataset Metadata**: Retrieve dataset metadata and export formats (DDI, Dublin Core, schema.org)
- 🛡️ **Type-Safe**: Built with Pydantic models for robust data validation
- ⚡ **Performance**: Built-in request caching for improved performance
- 🔧 **Configurable**: Flexible error handling, SSL verification, and session management
- 📚 **Well-Documented**: Comprehensive documentation with examples

### Current Features

- Retrieve server installation information and metadata
- Search datasets, dataverses, and files
- Advanced search with filters, facets, and geographic queries
- Retrieve dataset metadata and export formats
- High-level `DataverseDataset` wrapper with optional DDI XML variable enrichment for ingested tabular files
- Generate DCAT (`ap-hvd`, `ap`, `us`, `w3c`), CDIF 2.0 (`discovery`, `data_description`, combined, search results), Croissant (`crosswalk`, `native`, `auto`), DDI-Codebook (`xml`, `json`, `auto`), DDI-CDI, Markdown, and client code snippets
- `dartfx-crosswalk` plugin (`dataverse@6.0`) covering core `citation`, `geospatial`, and `socialscience` metadata blocks
- Bundled static known servers registry (`get_known_servers()`)
- Paginated result handling
- Comprehensive error handling
- Request caching support

## Requirements

- Python 3.12 or higher
- uv or pip for package management

### Command Line Interface

The toolkit includes a command-line interface `dartfx-dataverse` for quick discovery:

```bash
# List worldwide installations
dartfx-dataverse installations --limit 10

# Search Harvard Dataverse
dartfx-dataverse search "climate change" --per-page 5

# Get server information
dartfx-dataverse info dataverse.harvard.edu

# Inspect repository statistics & tabular file counts
dartfx-dataverse stats --country NL

# Incrementally harvest tabular data metadata (DDI, Croissant, Native, Schema.org)
dartfx-dataverse harvest ./harvested_data --server dataverse.harvard.edu --tabular --format ddi --limit 10

# Get dataset metadata (JSON)
dartfx-dataverse dataset doi:10.5683/SP3/FNS9EF -H borealisdata.ca

# Get dataset in DDI format
dartfx-dataverse dataset doi:10.5683/SP3/FNS9EF -H borealisdata.ca --export ddi

# List metadata blocks
dartfx-dataverse metadatablocks dataverse.harvard.edu
```

## Installation

> **Note**: This package is not yet published on PyPI. Please use the development installation method below.

### Development Installation (Current Method)

To install the package, clone the repository and install locally:

1. **Clone the Repository:**

   ```bash
   git clone https://github.com/DataArtifex/dataverse-toolkit.git
   cd dataverse-toolkit
   ```

2. **Install in Editable Mode:**

   Using uv (recommended):
   ```bash
   uv sync
   ```

   Or using pip:
   ```bash
   pip install -e ".[dev]"
   ```

3. **Using Hatch (Recommended for Development):**

   ```bash
   # Install Hatch
   uv tool install hatch

   # Activate development environment
   hatch shell

   # Run tests
   hatch run test
   ```

### Future PyPI Release

Once stable, this package will be released on [PyPI](https://pypi.org/). Installation will then be:

#### Using uv (Recommended)

```bash
# Install uv if you haven't already
curl -LsSf https://astral.sh/uv/install.sh | sh

# Install dartfx-dataverse
uv pip install dartfx-dataverse
```

#### Using pip

```bash
pip install dartfx-dataverse
```
## Quick Start

### Discover Dataverse Installations

Get a list of known Dataverse installations worldwide. This functionality leverages the community-maintained [dataverse-installations](https://github.com/IQSS/dataverse-installations) project:

```python
from dartfx.dataverse import fetch_dataverse_installations

# Fetch all known installations
installations = fetch_dataverse_installations()

# Display first 5
for installation in installations[:5]:
    print(f"{installation.name}: {installation.hostname}")
```

### Connect to a Server

Create a connection to a specific Dataverse server:

```python
from dartfx.dataverse import DataverseServer, ServerInstallation

# Create server installation object
harvard = ServerInstallation(
    name="Harvard Dataverse",
    hostname="dataverse.harvard.edu"
)

# Create server connection
server = DataverseServer(harvard)

# Get server information
info = server.get_server_info()
print(f"Server version: {info['status']}")
```

### Search for Datasets

Perform searches with various options:

```python
from dartfx.dataverse import SearchParameters

# Simple search
results = server.search_simple("climate change")
print(f"Found {results['data']['total_count']} results")

# Advanced search with parameters
params = SearchParameters(
    q="climate change",
    type="dataset",
    per_page=20,
    sort="date",
    order="desc",
    show_facets=True
)

results = server.search(params)
for item in results['data']['items']:
    print(f"- {item['name']}")
```

### More Examples

```python
# Search with filters
params = SearchParameters(
    q="*",
    type="dataset",
    fq=[
        "publicationDate:[2020 TO *]",  # From 2020 onwards
        "authorName:Smith"               # Author is Smith
    ]
)

# Geographic search
params = SearchParameters(
    q="environment",
    geo_point="42.3601,-71.0589",  # Boston, MA
    geo_radius="50"                 # 50 km radius
)

# Search with metadata fields
params = SearchParameters(
    q="health",
    metadata_fields=["citation", "identifier", "subjects"]
)
```

## Documentation

Comprehensive documentation is available, including:

- **Installation Guide**: Detailed installation instructions and requirements
- **Quick Start**: Get up and running in minutes
- **Usage Guide**: In-depth coverage of all features
- **API Reference**: Complete API documentation
- **Examples**: Real-world use cases and code examples
- **Contributing Guide**: How to contribute to the project

Visit the [full documentation](https://dataverse-toolkit.readthedocs.io/) for more details.

## Caching

The library automatically caches API requests to improve performance and reduce server load.

### Default Behavior
- **Backend**: In-memory (`memory`)
- **Persistence**: Cached data is lost when the Python process exits.
- **CLI Scope**: In the CLI, the cache is active only for the duration of a single command (effectively transient).

### Custom Configuration (Python API)
You can provide your own `requests_cache.CachedSession` to customize the caching behavior (e.g., using a persistent SQLite backend or setting an expiration time):

```python
import requests_cache
from dartfx.dataverse import DataverseServer

# Create a persistent cache with 24-hour expiration
session = requests_cache.CachedSession(
    'dataverse_cache',
    backend='sqlite',
    expire_after=86400  # 24 hours
)

server = DataverseServer(
    server="dataverse.harvard.edu",
    session=session
)
```

### Clearing the Cache
If you are using a persistent cache and need to clear it manually:

```python
# Clear all cached responses
server.session.cache.clear()
```

### Disabling Caching
To disable caching entirely, you can pass a standard `requests.Session`:

```python
import requests
from dartfx.dataverse import DataverseServer

server = DataverseServer(
    server="dataverse.harvard.edu",
    session=requests.Session()
)
```

## Project Status & Roadmap

### Current Version: 0.5.0 (Active Release)

This is an early development release. Expect the unexpected and breaking changes. Feedback and contributions are much appreciated.

### Roadmap

#### Completed Features (v0.5.0)
- [x] First-class Metadata Harvester & Sync subsystem (`dartfx-dataverse harvest`)
- [x] Repository statistics table with 24h caching (`dartfx-dataverse stats`)
- [x] Real-time query response latency indicators and performance ratings (`⚡`, `🟢`, `🟡`, `🔴`)
- [x] Fine-grained SSL certificate diagnostics and chain verification
- [x] Support for multi-format exports (`croissant`, `native`, `ddi`, `schema.org`, `datacite`)
- [x] Local storage root management via `DARTFX_DATAVERSE_REPOSITORY_ROOT` / `DARTFX_DATAVERSE_REPOSITORY`
- [x] Automatic `.env` loading using `python-dotenv`
- [x] Fast timestamp checks and SHA-256 hash manifest verification
- [x] Single-notice error classification and auto-skipping for unsupported format exporters
- [x] Default tabular filtering and configurable record limits

#### Completed Features (v0.1.x)
- [x] Dataset metadata retrieval (DDI, Dublin Core, DataCite)
- [x] Server information and versioning
- [x] Export formats discovery
- [x] Metadata block listing
- [x] Search API wrapper with caching
- [x] CLI for discovery and search

#### Future (v0.6.0+)
- [ ] File metadata retrieval
- [ ] Dataset and file download capabilities
- [ ] Download progress tracking and resuming
- [ ] Stable API (v1.0.0)
## Contributing

We welcome contributions! Here's how you can help:

### Getting Started

1. Fork the repository
2. Clone your fork: `git clone https://github.com/YOUR-USERNAME/dataverse-toolkit.git`
3. Create a feature branch: `git checkout -b feature/your-feature-name`
4. Set up development environment:
   ```bash
   uv tool install hatch
   hatch shell
   ```

### Development Workflow

```bash
# Run tests
hatch run test

# Run tests with coverage
hatch run cov

# Type checking
hatch run types:check

# Format code
ruff format .

# Lint code
ruff check . --fix
```

### Submitting Changes

1. Make your changes and add tests
2. Ensure all tests pass: `hatch run test`
3. Commit your changes: `git commit -am 'Add some feature'`
4. Push to your fork: `git push origin feature/your-feature-name`
5. Submit a pull request

See the [Contributing Guide](CONTRIBUTING.md) for detailed guidelines.

### Code of Conduct

This project follows the [Contributor Covenant Code of Conduct](CODE_OF_CONDUCT.md). By participating, you are expected to uphold this code.

## License

This project is licensed under the MIT License - see the [LICENSE.txt](LICENSE.txt) file for details.

## Acknowledgments

- Dataverse installations inventory provided by the community-maintained [IQSS/dataverse-installations](https://github.com/IQSS/dataverse-installations) project.
- Built with [Pydantic](https://docs.pydantic.dev/) for data validation
- Uses [Requests](https://requests.readthedocs.io/) and [requests-cache](https://requests-cache.readthedocs.io/) for HTTP operations
- Developed using [Hatch](https://hatch.pypa.io/) project manager
- Documentation built with [Sphinx](https://www.sphinx-doc.org/)

## Links

- **Source Code**: https://github.com/DataArtifex/dataverse-toolkit
- **Issue Tracker**: https://github.com/DataArtifex/dataverse-toolkit/issues
- **PyPI**: https://pypi.org/project/dartfx-dataverse/
- **Dataverse Project**: https://dataverse.org/

## Support

If you encounter issues or have questions:

1. Check the [documentation](https://dataverse-toolkit.readthedocs.io/)
2. Search [existing issues](https://github.com/DataArtifex/dataverse-toolkit/issues)
3. Create a [new issue](https://github.com/DataArtifex/dataverse-toolkit/issues/new) if needed

## Citation

If you use this package in your research, please cite:

```bibtex
@software{dartfx_dataverse,
  author = {Heus, Pascal},
  title = {dartfx-dataverse: A Python toolkit for Dataverse repositories},
  year = {2026},
  url = {https://github.com/DataArtifex/dataverse-toolkit}
}
```

---

**Maintained by** [Data Artifex](https://github.com/DataArtifex) | **Author**: Pascal Heus
