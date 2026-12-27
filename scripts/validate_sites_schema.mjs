import fs from "node:fs";
import { pathToFileURL } from "node:url";
import Ajv2020 from "ajv/dist/2020.js";

const schema = JSON.parse(fs.readFileSync("docs/sites.schema.json", "utf8"));
const ajv = new Ajv2020({ allErrors: true, strict: false });
export const validate = ajv.compile(schema);

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  for (const file of ["sites.json", "sites_wmn.json"]) {
    const path = "adler-core/data/" + file;
    const data = JSON.parse(fs.readFileSync(path, "utf8"));
    if (!validate(data)) {
      for (const error of validate.errors.slice(0, 25)) {
        const loc = error.instancePath || "(root)";
        console.error(`::error file=${path}::${loc}: ${error.message}`);
      }
      process.exitCode = 1;
      continue;
    }
    const disabled = data.sites.filter((site) => site.disabled).length;
    console.log(`${file}: schema OK, ${data.sites.length} entries, ${disabled} disabled before merge`);
  }
}
