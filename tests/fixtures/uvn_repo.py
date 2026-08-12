from __future__ import annotations

import subprocess
from pathlib import Path

APB_TXN = """package apb_pkg;
class apb_txn extends uvm_sequence_item;
  rand bit [31:0] addr;
  rand bit [31:0] data;
  `uvm_object_utils(apb_txn)
endclass
endpackage
"""

APB_MONITOR = """class apb_monitor extends uvm_monitor;
  uvm_analysis_port #(apb_txn) ap;
  apb_txn txn;
  function new(string name = "apb_monitor");
  endfunction
  task run_phase(uvm_phase phase);
  endtask
endclass
"""

APB_DRIVER = """class apb_driver extends uvm_driver;
  uvm_seq_item_pull_port #(apb_txn) seq_item_port;
  function new(string name = "apb_driver");
  endfunction
endclass
"""

APB_AGENT = """class apb_agent extends uvm_agent;
  apb_monitor mon;
  apb_driver drv;
  function new(string name = "apb_agent");
  endfunction
  function void build_phase(uvm_phase phase);
    mon = apb_monitor::create("mon", this);
    drv = apb_driver::create("drv", this);
  endfunction
endclass
"""

APB_BASE_SEQ = """class base_seq extends uvm_sequence;
  function new(string name = "base_seq");
  endfunction
endclass
"""

SPI_BASE_SEQ = """class base_seq extends uvm_sequence;
  rand int nops;
  function new(string name = "base_seq");
  endfunction
endclass
"""

APB_ENV = """class apb_env extends uvm_env;
  apb_agent agent;
  apb_scoreboard scb;
  apb_env_config cfg;
  function new(string name = "apb_env");
  endfunction
  function void build_phase(uvm_phase phase);
    if (!uvm_config_db #(apb_env_config)::get(this, "", "apb_cfg", cfg)) begin end
    agent = apb_agent::create("agent", this);
    scb = apb_scoreboard::create("scb", this);
  endfunction
  function void connect_phase(uvm_phase phase);
    agent.mon.ap.connect(scb.analysis_export);
  endfunction
endclass
"""

APB_SCOREBOARD = """class apb_scoreboard extends uvm_scoreboard;
  uvm_analysis_imp #(apb_txn) analysis_export;
  function new(string name = "apb_scoreboard");
  endfunction
endclass
"""

APB_ENV_CONFIG = """class apb_env_config extends uvm_object;
  rand bit is_active;
  rand int num_txns;
  function new(string name = "apb_env_config");
  endfunction
endclass
"""

APB_BASE_TEST = """class apb_base_test extends uvm_test;
  apb_env env;
  function new(string name = "apb_base_test");
  endfunction
  function void build_phase(uvm_phase phase);
    env = apb_env::create("env", this);
  endfunction
endclass
"""

APB_SMOKE_TEST = """class apb_smoke_test extends apb_base_test;
  function new(string name = "apb_smoke_test");
  endfunction
  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    apb_agent::set_type_override("apb_agent", "apb_agent_err");
    uvm_config_db #(apb_env_config)::set(this, "env", "apb_cfg", cfg);
    if ($value$plusargs("NUM_TXNS=%0d", n)) begin end
  endfunction
  task run_phase(uvm_phase phase);
    base_seq seq;
    seq = base_seq::create("seq");
    seq.start(env.agent);
  endfunction
endclass
"""

APB_IF = """interface apb_if;
  logic [31:0] paddr;
  logic [31:0] pwdata;
endinterface
"""

MAKEFILE = """SIM ?= vcs
compile:
\tvcs -f filelists/apb.f
regress: compile
\tpython3 scripts/run_regress.py
clean:
\trm -rf out
"""

FILELIST = """+incdir+uvc/apb
uvc/apb/apb_if.sv
-f filelists/apb_classes.f
"""

FILELIST_CLASSES = """uvc/apb/apb_txn.sv
uvc/apb/apb_monitor.sv
"""

RUN_SCRIPT = """import argparse
parser = argparse.ArgumentParser()
parser.add_argument("--test", required=True)
"""

REGRESS_YAML = """tests:
  - name: apb_smoke_test
    plusargs: ["NUM_TXNS=10"]
  - name: apb_base_test
"""

README = """# APB UVC

This testbench is the fastest in the world and supports 10 million txns/s.
Build with `make compile` and run tests with `make regress`.
"""

BIG_SV_CLASSES = "\n".join(
    f"""class big_helper_{i} extends uvm_object;
  bit [{i % 32}:0] field_{i};
  function new(string name = "big_helper_{i}");
  endfunction
endclass
"""
    for i in range(120)
)

FILES = {
    "uvc/apb/apb_txn.sv": APB_TXN,
    "uvc/apb/apb_monitor.sv": APB_MONITOR,
    "uvc/apb/apb_driver.sv": APB_DRIVER,
    "uvc/apb/apb_agent.sv": APB_AGENT,
    "uvc/apb/apb_base_seq.sv": APB_BASE_SEQ,
    "uvc/spi/spi_base_seq.sv": SPI_BASE_SEQ,
    "uvc/apb/apb_if.sv": APB_IF,
    "tb/apb_env.sv": APB_ENV,
    "tb/apb_scoreboard.sv": APB_SCOREBOARD,
    "tb/apb_env_config.sv": APB_ENV_CONFIG,
    "tb/apb_base_test.sv": APB_BASE_TEST,
    "tb/apb_smoke_test.sv": APB_SMOKE_TEST,
    "tb/big_generated.sv": BIG_SV_CLASSES,
    "Makefile": MAKEFILE,
    "filelists/apb.f": FILELIST,
    "filelists/apb_classes.f": FILELIST_CLASSES,
    "scripts/run_regress.py": RUN_SCRIPT,
    "regress/nightly.yaml": REGRESS_YAML,
    "README.md": README,
}


def git(repo: Path, *args: str) -> str:
    return (
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
        .stdout.decode()
        .strip()
    )


def create_source_repo(base: Path) -> Path:
    repo = base / "source_repo"
    repo.mkdir(parents=True)
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "t@t.t")
    git(repo, "config", "user.name", "t")
    for rel, content in FILES.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "initial dv repo")
    return repo


def commit_change(repo: Path, rel: str, content: str, message: str = "change") -> str:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    git(repo, "add", "-A")
    git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def create_vault(base: Path) -> Path:
    vault = base / "vault"
    vault.mkdir(parents=True)
    git(vault, "init", "-b", "main")
    git(vault, "config", "user.email", "t@t.t")
    git(vault, "config", "user.name", "t")
    git(vault, "commit", "--allow-empty", "-m", "init vault")
    return vault
