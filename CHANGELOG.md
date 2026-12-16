# Changelog

All notable changes to ForgeWeb will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- 🗂️ **Multi-site mode** (see `devdocs/MULTI-SITE.md`): one ForgeWeb manages every site checkout
  in `sites/`, with a site switcher, an optional shared registry, and separate content, database,
  config, branding and git per site. Single-site installs work as before.
- 📊 **First-party analytics** (`analytics/`, see `devdocs/ANALYTICS.md`): a ~1 KB cookieless
  beacon that ForgeWeb injects into built pages, a collector with pluggable storage
  (Cloudflare Worker + D1 by default, local JSON store, PostgreSQL), daily-salted visitor
  hashing with no IP/user-agent kept, bot filtering, a per-site origin allowlist, a
  token-protected stats API, and an **Analytics** page in the admin.

### Changed
- `ops/startup.sh` uses `PORT` from `.env`, and `stop` only stops this install's server. It used
  to stop whatever program was listening on port 8000.

### Fixed
- `/admin/` no longer serves files outside `admin/` (such as `.env`), databases or saved config,
  and the page editor API refuses dotfiles and `.git`.

## [0.5.0] - 2025-10-21

### Added
- 🚀 **Complete AI-powered static site generator** with local admin interface
- 🎨 **Advanced branding manager** with real-time color picker and logo upload
- 📝 **4-stage site setup wizard** for easy website creation
- 🔗 **GitHub Pages integration** with automated deployment workflows
- 📄 **HTML import functionality** for migrating existing websites
- 🎯 **Template-based content management** with dynamic page generation
- 🖥️ **Professional admin interface** with left sidebar navigation
- 🔧 **Enhanced Python Flask server** with comprehensive API endpoints
- 📱 **Responsive TailwindCSS design** with Buildly color scheme
- 🐳 **Docker and Kubernetes deployment** configurations
- ⚡ **Virtual environment setup** with automated dependency management
- 📊 **Site analytics and SEO optimization** tools
- 🎭 **Social media integration** and post generation
- 📰 **Article and blog management** system
- 🗺️ **Navigation and menu management** interface

### Technical Features
- **API Endpoints**: Complete REST API for site management
- **Site Generation**: Template processing and page creation system
- **File Management**: Advanced file operations and content handling
- **Environment Configuration**: Flexible .env-based configuration
- **CI/CD Workflows**: GitHub Actions for testing and deployment
- **Buildly Marketplace**: Full compliance with BSL-1.1 licensing

### Infrastructure
- **Production Ready**: Clean, optimized codebase
- **Scalable Architecture**: Modular design for extensions
- **Security**: Environment-based secrets management
- **Performance**: Optimized for fast loading and responsiveness
- **Documentation**: Comprehensive setup and usage guides

### Initial Release Highlights
- 🎉 **First stable release** of ForgeWeb
- ✅ **100% functional** admin interface and site generation
- 🏪 **Marketplace ready** for Buildly platform deployment
- 📦 **Complete package** with templates, assets, and documentation
- 🔒 **Enterprise ready** with professional licensing and support

---

### Coming Soon (Future Releases)
- **AI Content Assistant**: Enhanced AI-powered content generation
- **Advanced Analytics**: Detailed site performance tracking  
- **Plugin System**: Extensible architecture for custom functionality
- **Multi-site Management**: Handle multiple websites from one interface
- **Advanced Theming**: Custom theme creation and marketplace

For support and documentation, visit: https://docs.buildly.io/forgeweb