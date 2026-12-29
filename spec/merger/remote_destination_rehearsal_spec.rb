# frozen_string_literal: true

require "tmpdir"
require_relative "../../lib/discourse_merge/merger"
require_relative "../../lib/discourse_merge/verifier"

# Copy mode with local source files and destination files that stay in hosted storage.
RSpec.describe BulkImport::DiscourseMerge::Merger do
  fab!(:user)

  let(:remote_url) { "//hosted.s3.dualstack.us-west-2.amazonaws.com/original/1X/shared.png" }
  let(:shared) { Fabricate(:upload).tap { |upload| upload.update_columns(url: remote_url) } }
  let(:policy) do
    {
      "mode" => "copy",
      "source_upload_root" => @source.to_s,
      "destination_upload_root" => @destination.to_s,
      "source_hash_discrepancy_ids" => [],
    }
  end

  around do |example|
    Dir.mktmpdir do |directory|
      root = Pathname.new(directory).realpath
      @source = root.join("source").tap(&:mkpath)
      @destination = root.join("destination").tap(&:mkpath)
      example.run
    end
  end

  def source_row(id, contents, **values)
    relative = "original/1X/file-#{id}.png"
    path = @source.join(relative)
    path.dirname.mkpath
    path.write(contents)
    shared
      .attributes
      .merge(
        "id" => id,
        "user_id" => 11,
        "sha1" => Digest::SHA1.hexdigest(contents),
        "filesize" => contents.bytesize,
        "url" => "/uploads/default/#{relative}",
        **values.transform_keys(&:to_s),
      )
      .transform_values { |value| value&.to_s }
  end

  def merger_for(rows)
    source = instance_double(PG::Connection)
    allow(source).to receive(:exec).and_return(rows)
    # A real run copies on its own connection, separate from Active Record.
    @copied = []
    copy = instance_double(PG::Connection)
    allow(copy).to receive(:copy_data).and_yield
    allow(copy).to receive(:put_copy_data) do |values|
      @copied << Upload.column_names.zip(values).to_h
    end
    described_class.allocate.tap do |merger|
      {
        plan: Struct.new(:data).new({ "upload_policy" => policy }),
        raw_connection: copy,
        source_raw_connection: source,
        encoder: PG::TextEncoder::CopyRow.new,
        sequences: {
        },
        users: {
          11 => user.id,
        },
        uploads: {
        },
        original_authors: {
        },
        uploads_path: @source.to_s,
        source_base_url: "https://source.example",
        configuration:
          instance_double(
            BulkImport::DiscourseMerge::Configuration,
            preuploaded?: false,
            preserve_remote?: false,
            data: {
              "destination_url" => "https://destination.example",
            },
          ),
      }.each { |name, value| merger.instance_variable_set(:"@#{name}", value) }
      allow(merger).to receive(:checkpoint)
    end
  end

  def preflight(row, existing, allowed: [])
    runner = BulkImport::DiscourseMerge::Runner.allocate
    runner.instance_variable_set(
      :@configuration,
      instance_double(BulkImport::DiscourseMerge::Configuration, preserve_remote?: false),
    )
    runner.send(
      :verify_source_files,
      { "upload_policy" => policy.merge("source_hash_discrepancy_ids" => allowed) },
      { "source" => { "uploads" => [row] }, "destination" => { "uploads" => [existing] } },
    )
  end

  it "reuses a remote destination file and copies the other incoming files locally" do
    same = source_row(91, "shared bytes")
    shared.update_columns(sha1: same["sha1"], filesize: same["filesize"])
    other = source_row(92, "new bytes")
    merger = merger_for([same, other])

    merger.copy_uploads

    maps = merger.maps.fetch(:uploads)
    expect(maps.fetch(91)).to eq(shared.id)
    expect(shared.reload.url).to eq(remote_url)
    expect(merger.media_urls.fetch(same["url"])).to eq("https:#{remote_url}")
    expect(@copied.map { |row| row.values_at("id", "url") }).to eq([[maps.fetch(92), other["url"]]])
    expect(@destination.join("original/1X/file-92.png").read).to eq("new bytes")
    expect(@destination.join("original/1X/file-91.png")).not_to exist
  end

  it "checks identity without looking for the bytes of a reused remote file" do
    same = source_row(91, "shared bytes")
    shared.update_columns(sha1: same["sha1"], filesize: same["filesize"])
    merger = merger_for([same])
    merger.copy_uploads
    plan = Struct.new(:data).new({ "upload_policy" => policy })
    verifier = BulkImport::DiscourseMerge::Verifier.allocate
    { importer: merger, plan: plan, maps: merger.maps }.each do |name, value|
      verifier.instance_variable_set(:"@#{name}", value)
    end
    checks = {}
    allow(verifier).to receive(:check) { |name, &block| checks[name] = block.call }

    verifier.verify_uploads

    expect(checks).to eq("complete_upload_map" => true, "upload_91_identity" => true)
  end

  it "rejects unsafe remote matches before anything is changed" do
    row = source_row(91, "shared bytes")
    existing = row.merge("id" => "5", "url" => remote_url, "secure" => "f")

    expect { preflight(row, existing) }.not_to raise_error
    expect { preflight(row, existing.merge("filesize" => "1")) }.to raise_error(
      BulkImport::DiscourseMerge::Error,
      /inconsistent size metadata/,
    )
    expect { preflight(row, existing.merge("secure" => "t")) }.to raise_error(
      BulkImport::DiscourseMerge::Error,
      /protected destination upload 5/,
    )
    expect { preflight(row, existing, allowed: [91]) }.to raise_error(
      BulkImport::DiscourseMerge::Error,
      /hash collides: 91/,
    )
  end
end
