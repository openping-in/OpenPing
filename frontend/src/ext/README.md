# Extension points

An app built on this one adds or changes parts of it here, without editing any other file: its build
copies its own `src/ext/*` over these, and its own routes beside the others (TanStack Start finds them
by path). Each file holds the defaults for one area, so an area's code stays in that area's bundle.

The API's side of this is `api/app/plugins.py`.
