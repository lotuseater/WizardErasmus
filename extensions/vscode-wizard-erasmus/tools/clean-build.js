const fs = require('fs');
const path = require('path');

const root = path.resolve(__dirname, '..');

for (const name of ['out', 'out-test']) {
    fs.rmSync(path.join(root, name), { recursive: true, force: true });
}
