# Windows desktop architecture

The Workspaces window owns and positions a native Chrome window for the active persona. Other loaded personas keep their own Chrome processes and data directories. Chrome receives normal Windows keyboard and mouse input in its pane.

Windows UI Automation reads native tab titles and selection in manual browsing. SIELENT uses an opt-in Chrome DevTools session for CLI and MCP page actions. Windows tab identifiers are scoped to a window lifetime. Chrome manages real tab and session restoration. SIELENT stores the layout of its separate tab bar.

SQLite stores persona metadata and task leases. The local HTTP API binds to loopback. The Windows binary builder compiles the native tab helper from its C# source and packages Python and the original SIELENT application. Chrome is installed separately.
