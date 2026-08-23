// stage-to-world lays a directory of stage YAMLs out as a mywant world.
//
// The work itself lives in the stageworld package, because `mywant-rpg stage
// build` needs the same thing and a board built by two programs is a board that
// eventually disagrees with itself. This binary is the flag-parsing half, kept
// so existing scripts and the Makefile keep working.
package main

import (
	"flag"
	"os"

	"github.com/onelittlenightmusic/skills-rpg/stageworld"
)

func main() {
	var o stageworld.Options
	flag.StringVar(&o.StagesDir, "stages-dir", "server/stages", "directory containing stageN.yaml files")
	flag.StringVar(&o.WorldName, "world", "skills-rpg", "target mywant world name")
	flag.StringVar(&o.MywantURL, "mywant-url", os.Getenv("MYWANT_URL"), "mywant server base URL")
	flag.BoolVar(&o.OnlyAddMissing, "only-add-missing", false, "reconcile mode: add generated wants whose ID doesn't already exist in the currently active world, without opening a different world or clearing anything")
	flag.StringVar(&o.RPGWorld, "rpg-world", "", "skills-rpg world this board is for (default: the stages dir's basename)")
	flag.BoolVar(&o.DryRun, "dry-run", false, "print the generated wants as YAML and exit, without opening, clearing or writing to any world")
	flag.Parse()

	stageworld.Run(o)
}
