// sort-webpack-inputs.js: a webpack 5 plugin that makes chunking independent
// of build timing. An example, adapted from the fix for E1-S3-09 and E1-S3-10
// in ../../results/findings.md. Not a library: read it, then adapt it.
//
// Why: Next.js adds pages to webpack's entries in the order their files
// finish reading. webpack keeps its modules, and the links from each module
// to the modules it imports, in the order they finish resolving. Chunks and
// chunk ids follow those orders, so a slow disk or a busy CPU can change the
// output. In our measurement, sorting the entries alone was not enough:
// builds with added delays still moved chunk ids until the modules and the
// links were sorted too. Sorted here, before webpack makes any chunk, every
// timing we tried gave the same output as a build without delays.
//
// Use in next.config.js (client build only):
//
//   const sortWebpackInputs = require("./sort-webpack-inputs");
//   module.exports = {
//     generateBuildId: () => process.env.APP_VERSION || "dev",  // no random build ID (E1-S3-01)
//     webpack: (config, { isServer }) => {
//       if (!isServer) config.plugins.push(sortWebpackInputs);
//       return config;
//     },
//   };
//
// The plugin depends on webpack 5 internals (compilation.entries,
// compilation.modules and moduleGraph). It fails the build rather than ship
// unsorted output if those change.

const byString = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

const sortWebpackInputs = {
  apply(compiler) {
    compiler.hooks.thisCompilation.tap("SortWebpackInputs", (compilation) => {
      compilation.hooks.seal.tap("SortWebpackInputs", () => {
        // 1. Entries, by name.
        const entries = [...compilation.entries].sort(([a], [b]) => byString(a, b));
        compilation.entries.clear();
        for (const [name, entry] of entries) compilation.entries.set(name, entry);

        // 2. Modules, by identifier.
        const modules = [...compilation.modules].sort((a, b) => byString(a.identifier(), b.identifier()));
        compilation.modules.clear();
        for (const module of modules) compilation.modules.add(module);

        // 3. Each module's outgoing links: by the module they lead to, then by
        // where the import sits in the module (the chain of blocks down to it
        // and its index there, which is unique within the module). webpack
        // walks these links to find a chunk's root modules, which name
        // unnamed chunks.
        const graph = compilation.moduleGraph;
        const blockPath = (block) =>
          block && block.parent ? `${blockPath(block.parent)}/${block.parent.blocks.indexOf(block)}` : "";
        const keys = new Map();
        const key = (link) => {
          let k = keys.get(link);
          if (k === undefined) {
            const dep = link.dependency;
            const where = dep ? `${blockPath(graph.getParentBlock(dep))}#${graph.getParentBlockIndex(dep)}` : "";
            k = `${link.module ? link.module.identifier() : ""}|${where}`;
            keys.set(link, k);
          }
          return k;
        };
        for (const module of modules) {
          const links = graph.getOutgoingConnections(module);
          if (links.size === 0) continue;
          // webpack 5 keeps them in a Set of its own. Emptied and refilled in
          // order, it also drops the views it cached from the old order.
          if (!(links instanceof Set)) {
            throw new Error("SortWebpackInputs: webpack's module links are no longer a Set");
          }
          const sorted = [...links].sort((a, b) => byString(key(a), key(b)));
          links.clear();
          for (const link of sorted) links.add(link);
          keys.clear();
        }
      });
    });
  },
};

module.exports = sortWebpackInputs;
