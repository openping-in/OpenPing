// Install and first call for each SDK. The full guides live in the docs.
export const SDKS = [
  { name: "Python", guide: "sdk-python", install: "pip install openping", code: `import os
import openping

client = openping.ApiClient(openping.Configuration(
    host=os.environ["OPENPING_URL"],
    access_token=os.environ["OPENPING_TOKEN"],
))
print(openping.ContactsApi(client).list_contacts(limit=10)["total"])` },
  { name: "TypeScript", guide: "sdk-typescript", install: "npm install @openping/sdk", code: `import { Configuration, ContactsApi } from "@openping/sdk"

const config = new Configuration({
  basePath: process.env.OPENPING_URL,
  accessToken: process.env.OPENPING_TOKEN,
})
const list = await new ContactsApi(config).listContacts({ limit: 10 })
console.log(list.total)` },
  { name: "Rust", guide: "sdk-rust", install: "cargo add openping --git https://github.com/openping-in/OpenPing-SDK --tag v0.1.1", code: `use openping::apis::{configuration::Configuration, contacts_api};

let config = Configuration {
    base_path: std::env::var("OPENPING_URL")?,
    bearer_access_token: Some(std::env::var("OPENPING_TOKEN")?),
    ..Default::default()
};
let list = contacts_api::list_contacts(&config, Some(10), None, None, None, None).await?;
println!("{}", list["total"]);` },
  { name: "Go", guide: "sdk-go", install: "go get github.com/openping-in/OpenPing-SDK/go", code: `config := openping.NewConfiguration()
config.Servers = openping.ServerConfigurations{{URL: os.Getenv("OPENPING_URL")}}
config.AddDefaultHeader("Authorization", "Bearer "+os.Getenv("OPENPING_TOKEN"))

client := openping.NewAPIClient(config)
list, _, err := client.ContactsAPI.ListContacts(context.Background()).Limit(10).Execute()` },
  { name: "PHP", guide: "sdk-php", install: `git clone --branch v0.1.1 https://github.com/openping-in/OpenPing-SDK.git
composer config repositories.openping path ./OpenPing-SDK/php
composer require openping/openping`, code: `$config = (new OpenPing\\Configuration())
    ->setHost(getenv('OPENPING_URL'))
    ->setAccessToken(getenv('OPENPING_TOKEN'));

$contacts = new OpenPing\\Api\\ContactsApi(new GuzzleHttp\\Client(), $config);
echo $contacts->listContacts(limit: 10)->total;` },
]
