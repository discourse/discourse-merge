# frozen_string_literal: true

require "tmpdir"
require "pg"
require "stringio"
require_relative "../../lib/discourse_merge/configuration"
require_relative "../../lib/discourse_merge/runner"

RSpec.describe BulkImport::DiscourseMerge::Runner, "#preflight" do
  around do |example|
    Dir.mktmpdir do |directory|
      @project = Pathname.new(directory)
      example.run
    end
  end

  let(:required) do
    ActiveRecord::Base.connection_pool.migration_context.migrations.map { |m| m.version.to_s }.sort
  end

  def site(name, versions)
    connection = instance_double(PG::Connection, db: name, close: nil)
    result = instance_double(PG::Result, column_values: versions)
    allow(connection).to receive(:exec).with(/FROM schema_migrations/).and_return(result)
    allow(connection).to receive(:exec).with(/site_settings.*title/m).and_return(
      [{ "title" => name, "topics" => "1" }],
    )
    connection
  end

  def check(source, destination)
    config =
      instance_double(
        BulkImport::DiscourseMerge::Configuration,
        directory: @project,
        upload_mode: "preserve_remote",
      )
    progress = BulkImport::DiscourseMerge::Progress.new(output: StringIO.new)
    runner = described_class.new(config, progress: progress)
    allow(runner).to receive(:connect).with("destination").and_return(
      site("discourse", destination),
    )
    allow(runner).to receive(:open_source).and_return(site("incoming_forum", source))
    allow(BulkImport::DiscourseMerge::Connections).to receive(:verify_destination!)
    allow(BulkImport::DiscourseMerge::Environment).to receive(:check!)
    allow(BackupRestore).to receive(:is_operation_running?).and_return(false)
    allow(SiteSetting).to receive(:disable_emails).and_return("yes")
    runner.preflight(setup_only: true)
  end

  it "blocks an unmigrated source before mapping" do
    expect { check(required[0...-1], required) }.to raise_error(
      BulkImport::DiscourseMerge::Error,
      %r{source needs core/plugin migrations},
    )
    expect(JSON.parse(@project.join("preflight-setup.json").read).fetch("status")).to eq("blocked")
  end

  it "blocks an unmigrated destination before mapping" do
    expect { check(required, required[0...-1]) }.to raise_error(
      BulkImport::DiscourseMerge::Error,
      %r{destination needs core/plugin migrations},
    )
  end

  it "blocks a missing intermediate migration even when the latest IDs match" do
    expect { check(required.drop(1), required) }.to raise_error(
      BulkImport::DiscourseMerge::Error,
      %r{source needs core/plugin migrations},
    )
  end

  it "blocks divergent latest IDs even when installed migrations are present" do
    expect { check(required + ["99991231235959"], required) }.to raise_error(
      BulkImport::DiscourseMerge::Error,
      /Latest migrations differ/,
    )
  end

  it "accepts two copies with the installed migrations applied" do
    expect(check(required, required).fetch("status")).to eq("ready")
  end
end
