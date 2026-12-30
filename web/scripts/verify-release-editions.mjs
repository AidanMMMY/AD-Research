import { readFileSync } from 'node:fs';
import { strictEqual } from 'node:assert';

// The weekly mailer reads the built file, independently of the bundled UI.
const source = readFileSync(new URL('../src/components/releaseEditions.json', import.meta.url));
const built = readFileSync(new URL('../dist/release-editions.json', import.meta.url));
strictEqual(built.equals(source), true, 'Weekly email and in-app release manifests differ');
console.log('Verified release manifest', JSON.parse(source.toString())[0].id);
