// wowsimgen — harnais de sim theorycraft GÉNÉRIQUE (toutes classes/specs MoP).
// Calqué sur cmd/warlocksim mais SANS code class-specific : le gear est au format riche
// {id,ilvl,...} (inférence ilvl→upgradeStep en Go via core.ItemsByID), et le oneof de
// spec est attaché depuis du protojson ({"<specKey>":{...}}) — donc n'importe laquelle des
// 34 specs marche sans switch Go. Le canon par spec (class/race/talents/glyphs/options/conso/
// APL/EP) est de la DONNÉE (config issue du registre Player-CR), pas du code.
//
// Usage : wowsimgen -config cfg.json [-mode dps|weights|stats] [-targets N] [-duration S] [-iterations N]
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"os"

	"github.com/wowsims/mop/sim"
	"github.com/wowsims/mop/sim/core"
	"github.com/wowsims/mop/sim/core/proto"
	"google.golang.org/protobuf/encoding/protojson"
)

type GearItem struct {
	ID      int32   `json:"id"`
	Enchant int32   `json:"enchant"`
	Gems    []int32 `json:"gems"`
	Reforge int32   `json:"reforge"`
	Upgrade int32   `json:"upgrade"`
	Tinker  int32   `json:"tinker"`
	Ilvl    int32   `json:"ilvl"`
}

type Consumables struct {
	FlaskId  int32 `json:"flaskId"`
	FoodId   int32 `json:"foodId"`
	PotId    int32 `json:"potId"`
	PrepotId int32 `json:"prepotId"`
}

type Config struct {
	Class       string          `json:"class"`       // proto.Class (ex "ClassHunter")
	Race        string          `json:"race"`        // proto.Race (ex "RaceOrc")
	Talents     string          `json:"talents"`     // chiffres wowhead
	Glyphs      []int32         `json:"glyphs"`      // major1..3
	SpecKey     string          `json:"specKey"`     // clé oneof protojson (ex "beastMasteryHunter")
	SpecOptions json.RawMessage `json:"specOptions"` // protojson du message <Spec> (ex {"options":{"classOptions":{...}}})
	Gear        []GearItem      `json:"gear"`
	Consumables *Consumables    `json:"consumables"`
	AplDir      string          `json:"aplDir"`
	AplDefault  string          `json:"aplDefault"`
	AplMulti    string          `json:"aplMulti"`
	EpRefStat   string          `json:"epRefStat"`
	StatsToWeigh []string       `json:"statsToWeigh"`
	Distance    float64         `json:"distance"`
	Duration    float64         `json:"duration"`
	Targets     int             `json:"targets"`
	Iterations  int32           `json:"iterations"`
}

func parseStat(name string) proto.Stat {
	if v, ok := proto.Stat_value[name]; ok {
		return proto.Stat(v)
	}
	log.Fatalf("stat inconnue: %q", name)
	return 0
}

func buildPlayer(cfg *Config) *proto.Player {
	// gear : inférence ilvl -> upgradeStep via la DB d'items (comme warlocksim)
	items := make([]*proto.ItemSpec, len(cfg.Gear))
	for i, g := range cfg.Gear {
		up := g.Upgrade
		if up == 0 && g.Ilvl > 0 {
			if it, ok := core.ItemsByID[g.ID]; ok {
				for step, so := range it.ScalingOptions {
					if so.Ilvl == g.Ilvl {
						up = step
						break
					}
				}
			}
		}
		items[i] = &proto.ItemSpec{Id: g.ID, Enchant: g.Enchant, Gems: g.Gems,
			Reforging: g.Reforge, Tinker: g.Tinker, UpgradeStep: proto.ItemLevelState(up)}
	}
	glyphs := &proto.Glyphs{}
	if len(cfg.Glyphs) > 0 {
		glyphs.Major1 = cfg.Glyphs[0]
	}
	if len(cfg.Glyphs) > 1 {
		glyphs.Major2 = cfg.Glyphs[1]
	}
	if len(cfg.Glyphs) > 2 {
		glyphs.Major3 = cfg.Glyphs[2]
	}
	clEnum, ok := proto.Class_value[cfg.Class]
	if !ok {
		log.Fatalf("classe inconnue: %q (ex ClassHunter)", cfg.Class)
	}
	raceEnum, ok := proto.Race_value[cfg.Race]
	if !ok {
		log.Fatalf("race inconnue: %q (ex RaceOrc)", cfg.Race)
	}
	cons := &proto.ConsumesSpec{}
	if cfg.Consumables != nil {
		cons = &proto.ConsumesSpec{FlaskId: cfg.Consumables.FlaskId, FoodId: cfg.Consumables.FoodId,
			PotId: cfg.Consumables.PotId, PrepotId: cfg.Consumables.PrepotId}
	}
	p := &proto.Player{
		Name: "Player", Race: proto.Race(raceEnum), Class: proto.Class(clEnum),
		Equipment: &proto.EquipmentSpec{Items: items}, TalentsString: cfg.Talents, Glyphs: glyphs,
		Consumables: cons, Buffs: core.FullIndividualBuffs, ReactionTimeMs: 200,
		DistanceFromTarget: cfg.Distance,
	}
	// spec oneof : attaché depuis protojson {"<specKey>": <specOptions>} (générique, zéro switch)
	if cfg.SpecKey == "" {
		log.Fatal("specKey manquant (ex \"beastMasteryHunter\")")
	}
	opts := cfg.SpecOptions
	if len(opts) == 0 {
		opts = []byte("{}")
	}
	specJSON := fmt.Sprintf(`{"%s":%s}`, cfg.SpecKey, string(opts))
	tmp := &proto.Player{}
	if err := (protojson.UnmarshalOptions{DiscardUnknown: true}).Unmarshal([]byte(specJSON), tmp); err != nil {
		log.Fatalf("protojson spec (%s): %v", cfg.SpecKey, err)
	}
	if tmp.GetSpec() == nil {
		log.Fatalf("specKey %q n'a posé aucun oneof — clé JSON erronée ?", cfg.SpecKey)
	}
	p.Spec = tmp.Spec
	// APL depuis les presets UI de la spec
	aplName := cfg.AplDefault
	if aplName == "" {
		aplName = "default"
	}
	if cfg.Targets > 1 && cfg.AplMulti != "" {
		aplName = cfg.AplMulti
	}
	if cfg.AplDir != "" {
		p.Rotation = core.GetAplRotation(cfg.AplDir, aplName).Rotation
	}
	return p
}

func main() {
	cfgPath := flag.String("config", "", "config JSON")
	mode := flag.String("mode", "dps", "dps|weights|stats")
	targets := flag.Int("targets", 0, "override target count")
	duration := flag.Float64("duration", 0, "override duration s")
	iters := flag.Int("iterations", 0, "override iterations")
	flag.Parse()
	sim.RegisterAll()

	data, err := os.ReadFile(*cfgPath)
	if err != nil {
		log.Fatal(err)
	}
	cfg := &Config{Distance: 25, Duration: 300, Targets: 1, Iterations: 10000}
	if err := json.Unmarshal(data, cfg); err != nil {
		log.Fatal(err)
	}
	if *targets > 0 {
		cfg.Targets = *targets
	}
	if *duration > 0 {
		cfg.Duration = *duration
	}
	if *iters > 0 {
		cfg.Iterations = int32(*iters)
	}

	player := buildPlayer(cfg)
	raid := core.SinglePlayerRaidProto(player, core.FullPartyBuffs, core.FullRaidBuffs, core.FullDebuffs)
	encounter := core.MakeSingleTargetEncounter(0.0)
	encounter.Duration = cfg.Duration
	for len(encounter.Targets) < cfg.Targets {
		encounter.Targets = append(encounter.Targets, encounter.Targets[0])
	}
	simOpts := &proto.SimOptions{Iterations: cfg.Iterations, RandomSeed: 42}

	switch *mode {
	case "weights":
		stw := make([]proto.Stat, 0, len(cfg.StatsToWeigh))
		for _, s := range cfg.StatsToWeigh {
			stw = append(stw, parseStat(s))
		}
		ref := proto.Stat_StatAttackPower
		if cfg.EpRefStat != "" {
			ref = parseStat(cfg.EpRefStat)
		}
		swr := &proto.StatWeightsRequest{
			Player: player, RaidBuffs: core.FullRaidBuffs, PartyBuffs: core.FullPartyBuffs, Debuffs: core.FullDebuffs,
			Encounter: encounter, SimOptions: simOpts, StatsToWeigh: stw, EpReferenceStat: ref,
		}
		out, _ := protojson.Marshal(core.StatWeights(swr))
		fmt.Println(string(out))
	case "stats":
		csr := &proto.ComputeStatsRequest{Raid: raid, Encounter: encounter}
		out, _ := protojson.Marshal(core.ComputeStats(csr))
		fmt.Println(string(out))
	default:
		res := core.RunRaidSim(&proto.RaidSimRequest{Raid: raid, Encounter: encounter, SimOptions: simOpts})
		if res.Error != nil {
			log.Fatalf("sim error: %v", res.Error.Message)
		}
		m := res.RaidMetrics.Parties[0].Players[0]
		acts := map[string]interface{}{}
		for _, a := range m.Actions {
			if a.Id == nil {
				continue
			}
			sid := a.Id.GetSpellId()
			if sid == 0 {
				continue
			}
			var casts int32
			var dmg float64
			for _, tm := range a.Targets {
				casts += tm.Casts
				dmg += tm.Damage + tm.CritDamage + tm.TickDamage + tm.CritTickDamage
			}
			acts[fmt.Sprint(sid)] = map[string]interface{}{"casts": casts, "perMin": float64(casts) / (cfg.Duration / 60.0), "dmg": dmg}
		}
		b, _ := json.Marshal(map[string]interface{}{"dps": m.Dps.Avg, "dpsStdev": m.Dps.Stdev,
			"targets": cfg.Targets, "duration": cfg.Duration, "actions": acts})
		fmt.Println(string(b))
	}
}
