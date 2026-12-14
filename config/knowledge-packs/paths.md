# Resolving symbolic links

Path.resolve follows symbolic links and removes parent components. With strict mode enabled, a missing path raises an error. Resolve before comparing locations, but remember that a later file operation may see a different directory entry. Test dangling links separately.
