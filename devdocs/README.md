# ForgeWeb Developer Documentation

This folder contains all technical documentation for ForgeWeb development, deployment, and architecture.

## 📚 Documentation Index

### Quick Start
- **[QUICK-REFERENCE.md](QUICK-REFERENCE.md)** - ⚡ Quick commands and common tasks
- **[INSTALL.md](INSTALL.md)** - Installation and setup instructions
- **[SETUP-REPO.md](SETUP-REPO.md)** - Repository setup for GitHub Pages

### Getting Started
- **[INSTALL.md](INSTALL.md)** - Installation and setup instructions
- **[SETUP-REPO.md](SETUP-REPO.md)** - Repository setup for GitHub Pages

### Architecture & Design
- **[ARCHITECTURE.md](ARCHITECTURE.md)** - System architecture and design decisions
- **[admin-architecture.md](admin-architecture.md)** - Admin interface architecture
- **[STATIC-ASSETS.md](STATIC-ASSETS.md)** - Static assets system and branding

### Features
- **[BRANDING.md](BRANDING.md)** - Branding system documentation
- **[ANALYTICS.md](ANALYTICS.md)** - First-party, cookieless analytics: beacon, collector (Cloudflare / JSON / Postgres), stats API, admin view
- **[SUBMODULE-GUIDE.md](SUBMODULE-GUIDE.md)** - Git submodules guide

### Deployment
- **[DEPLOYMENT.md](DEPLOYMENT.md)** - Main deployment guide
- **[admin-deployment.md](admin-deployment.md)** - Admin-specific deployment
- **[ops-deployment.md](ops-deployment.md)** - Operations and Docker deployment
- **[ci-setup.md](ci-setup.md)** - CI/CD pipeline setup

## 🔍 Quick Reference

**New to ForgeWeb?** Start with [QUICK-REFERENCE.md](QUICK-REFERENCE.md) for common commands and tasks!

### For New Developers
1. Start with [INSTALL.md](INSTALL.md)
2. Read [ARCHITECTURE.md](ARCHITECTURE.md)
3. Check [STATIC-ASSETS.md](STATIC-ASSETS.md) for branding system

### For Deployment
1. See [DEPLOYMENT.md](DEPLOYMENT.md) for general deployment
2. Check [ops-deployment.md](ops-deployment.md) for Docker/Kubernetes
3. Review [ci-setup.md](ci-setup.md) for CI/CD

### For Customization
1. Read [BRANDING.md](BRANDING.md) for branding system
2. Check [STATIC-ASSETS.md](STATIC-ASSETS.md) for CSS/JS customization
3. See [admin-architecture.md](admin-architecture.md) for admin features

## 📁 Other Documentation

- **Root README.md** - Main project README (kept in root)
- **LICENSE.md** - Project license (kept in root)
- **CHANGELOG.md** - Version history (kept in root)
- **assets/README.md** - Assets folder documentation
- **templates/README.md** - Templates folder documentation

## 🤝 Contributing

When adding new documentation:
1. Create the file in the `devdocs/` folder
2. Use descriptive filenames (lowercase with hyphens)
3. Add an entry to this README index
4. Keep documentation focused and concise
5. Update existing docs when features change

**See [CONTRIBUTING-DOCS.md](CONTRIBUTING-DOCS.md) for complete guidelines.**

## 📝 Documentation Standards

- Use Markdown format
- Include code examples where applicable
- Add diagrams for complex systems
- Keep language clear and concise
- Update date at top of file when editing
- Link to related documentation

## 🔧 Maintenance

This documentation is maintained alongside the ForgeWeb codebase. When making code changes that affect functionality:

1. Update relevant documentation
2. Increment version in CHANGELOG.md
3. Review cross-references
4. Test instructions/examples

---

**Last Updated:** November 21, 2025
