#!/usr/bin/env bash
set -euo pipefail
cd /var/www/discourse
fixture=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
export RAILS_ENV=production DISCOURSE_HOSTNAME=merge.example.test DISCOURSE_DB_HOST=/var/run/postgresql DISCOURSE_DISABLE_EMAILS=yes MERGE_FIXTURE=1
project=/tmp/member-review-project
install -d -o discourse -g discourse -m 0700 "$project"
cat > "$project/merge.yml" <<'YAML'
source: { dbname: fixture_source, host: /var/run/postgresql, user: discourse }
destination: { dbname: discourse, host: /var/run/postgresql, user: discourse }
source_url: https://merge.example.test
destination_url: https://merge.example.test
namespace: fixture
upload_mode: copy
source_upload_root: /tmp/source-uploads
destination_upload_root: /shared/uploads/default
include_private_messages: false
import_tags: false
YAML
cp -a /shared/uploads/default /tmp/source-uploads
for stage in source destination; do
  db=discourse
  if test "$stage" = source; then db=fixture_source; fi
  sudo -HEu discourse env BUNDLE_WITH=generic_import DISCOURSE_DB_NAME="$db" FIXTURE_STAGE="$stage" bundle exec rails runner "$fixture/member_review.rb"
done
cli() {
  sudo -HEu discourse env BUNDLE_WITH=generic_import script/disco merge "$@" --directory "$project"
}
cli export
sudo -HEu discourse env BUNDLE_WITH=generic_import bundle exec ruby -rcsv -e '
  path = ARGV.fetch(0)
  rows = CSV.read(path, headers: true)
  rows.each do |row|
    if %w[General Uncategorized].include?(row["source_path"])
      row["action"] = "reuse"
    else
      row["action"] = "exclude"
      row["destination"] = nil
    end
  end
  File.write(path, rows.to_csv)
' "$project/mappings/categories.csv"
cli export-workbook
python3 - "$project/mappings.xlsx" <<'PYTHON'
import sys
import xml.etree.ElementTree as ET
import zipfile

with zipfile.ZipFile(sys.argv[1]) as workbook:
    assert workbook.testzip() is None
    root = ET.fromstring(workbook.read("xl/workbook.xml"))
    tabs = [sheet.attrib["name"] for sheet in root.findall(".//{*}sheet")]
    assert {"Start Here", "Review", "Settings"} <= set(tabs), tabs
    print(f"XLSX export verified: {len(tabs)} tabs ({', '.join(tabs)}).")
PYTHON
review_plan() {
  cli plan
  sudo -HEu discourse env BUNDLE_WITH=generic_import bundle exec ruby -rjson -e '
  topic, post = JSON.parse(File.read("/tmp/fixture-source-reply.json"))
  keys = JSON.parse(File.read(ARGV.fetch(0))).fetch("redirects").fetch("rows").to_h { |row| [row.fetch("key"), row.fetch("source_id")] }
  abort "Expected one canonical reply lookup in preview" unless keys["fixture/t/#{topic}/7"] == post && !keys.key?("fixture/p/#{post}")
' "$project/plan.json"
}
review_plan
reviewed=$(sha256sum "$project/plan.json" | cut -d" " -f1)
echo "Reviewed plan SHA-256: $reviewed"
source "$fixture/recovery.sh"
rehearse_recovery
review_plan
recovered=$(sha256sum "$project/plan.json" | cut -d" " -f1)
test "$recovered" != "$reviewed"
echo "Reviewed regenerated plan SHA-256: $recovered"
reviewed=$recovered
cli apply --plan-sha256 "$reviewed"
cli verify
cli report
cp "$project/account-outcomes.csv" /tmp/first-report.csv
cli report
cmp /tmp/first-report.csv "$project/account-outcomes.csv"
sudo -HEu discourse env BUNDLE_WITH=generic_import bundle exec ruby -rcsv -e '
  rows = CSV.read(ARGV.fetch(0), headers: true).map(&:fields)
  expected = [
    ["Before","FinalName","Matched by email","true"], ["Second","FinalName","Matched by email","true"],
    ["KeptName","KeptName","Matched by email","false"], ["Unrelated","Unrelated_2","Created after username collision","true"]
  ]
  abort "Unexpected account outcomes: #{rows.inspect}" unless rows == expected.sort
' "$project/account-outcomes.csv"
echo "Account outcome report matched all four expected rows on two identical runs."
