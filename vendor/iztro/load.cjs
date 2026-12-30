// Local convenience loader (not an upstream file).
// iztro's UMD bundle expects a browser-like global `self`; provide it in Node
// before requiring the unmodified bundle.
if (typeof globalThis.self === 'undefined') globalThis.self = globalThis;
module.exports = require('./iztro.min.js');
