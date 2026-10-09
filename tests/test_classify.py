"""The rule engine and the agent adjudication round trip, on synthetic papers (no library, no network, no model).
    python3 -m unittest discover -s tests -v"""
import contextlib, io, unittest

from zotero_librarian import classify, llm, taxonomy as tx
from zotero_librarian.classify import _rx

ABSTRACT = ("We present a vision-language-action policy for dexterous manipulation. Experiments on a real Franka Panda arm with a "
            "Robotiq gripper show that our imitation learning approach trained from human demonstrations outperforms baselines. "
            "We use a diffusion policy with action chunking.")
BODY = ABSTRACT + ("\n\nExperiments. All real-world experiments are conducted on a Franka Panda arm with a 2F-85 gripper. The diffusion "
                   "policy predicts action chunks of 16 steps. We use flow matching as a baseline.\n\nReferences\n[1] Diffusion policy.")
AGENT = dict(kind="agent", model="agent", url="", key="", timeout=1)


class Patterns(unittest.TestCase):
    def test_alternative_is_case_sensitive_only_when_it_has_capitals(self):
        self.assertTrue(_rx(r"\bALOHA\b").search("we use ALOHA")); self.assertFalse(_rx(r"\bALOHA\b").search("we use aloha"))
        self.assertTrue(_rx("bimanual").search("A BIMANUAL system"))
        self.assertTrue(_rx(r"bimanual|\bALOHA\b").search("BIMANUAL")); self.assertFalse(_rx(r"bimanual|\bALOHA\b").search("aloha"))

    def test_every_taxonomy_pattern_compiles(self):
        for tag, r in tx.RULES.items():
            for p in r.get("patterns", []) + r.get("weak", []): _rx(p)
        for c in tx.COLLECTION_RULES:
            for p in c.get("patterns", []) + c.get("title_patterns", []) + c.get("boundary_patterns", []) + c.get("not_in_title", []): _rx(p)

    def test_rules_only_reference_known_tags_and_families(self):
        """The keys classify.py reads: excludes / excluded_by / weak_with / implies / requires name tags, strip / head_only name
        families, boundary_with a collection — a typo there would only surface as a KeyError on a real paper."""
        known, fams = set(tx.RULES), set(tx.FAMILIES)
        for c in tx.COLLECTION_RULES:
            self.assertTrue(set(c.get("requires", [])) <= known, c["name"]); self.assertTrue(set(c.get("strip", [])) <= fams, c["name"])
            if c.get("boundary_with"): self.assertIn(c["boundary_with"], tx.COLLECTIONS, c["name"])
        for tag, r in tx.RULES.items():
            for key in ("implies", "excluded_by", "weak_with"): self.assertTrue(set(r.get(key, [])) <= known, f"{tag}.{key}")
            self.assertTrue({x["tag"] if isinstance(x, dict) else x for x in r.get("excludes", [])} <= known, f"{tag}.excludes")
            for key in ("strip", "head_only"): self.assertTrue(set(r.get(key, [])) <= fams, f"{tag}.{key}")


class Rules(unittest.TestCase):
    def test_manipulation_paper(self):
        sg = classify.suggest("DexVLA: Dexterous Manipulation with Vision-Language-Action Models", ABSTRACT, BODY)
        self.assertEqual(sg["collection"], "Dex-Manipulation")
        for t in ("method:vla", "embod:gripper", "embod:single-arm", "tech:action-chunking", "tech:diffusion", "modality:vision", "modality:language"):
            self.assertIn(t, sg["sure"], t)
        self.assertIn("tech:flow-matching", sg["maybe"])                 # a baseline mention in the body: candidate, not assigned
        self.assertEqual(sg["flags"], [])

    def test_hardware_named_in_related_work_is_a_candidate_not_a_tag(self):
        a = "We introduce a tactile-driven imitation learning system for cable tracing on a Tesollo DG-5F dexterous hand."
        body = a + ("\n\nRelated work. Most prior work uses parallel-jaw grippers [5]; existing approaches with parallel-jaw grippers "
                    "rely on explicit state estimation. Prior parallel-jaw gripper systems close a feedback loop on cable pose.\n\n"
                    "Experiments. The hand pinches the cable between thumb and index finger; a parallel-jaw gripper holds the far end.")
        sg = classify.suggest("Touch2Trace", a, body)
        self.assertIn("embod:dex-hand", sg["sure"]); self.assertNotIn("embod:gripper", sg["sure"]); self.assertIn("embod:gripper", sg["maybe"])

    def test_appendix_after_the_reference_list_is_kept(self):
        """NeurIPS / CoRL layout: References, then Appendix A with the robot setup. The list is cut, the appendix is not."""
        a = "We study viewpoint robustness of flow-based VLA policies using a scene RGB image, language and proprioception."
        refs = "\n".join(f"[{i}] A. Author, B. Author. Some robot learning paper. In Proc. CoRL, 20{20 + i % 6}." for i in range(12))
        method = "\n\nMethod. We regularize the action-flow velocity field with a cross-view consistency loss on action-equivalent view pairs. " * 12
        body = (a + method + "\n\nReferences\n" + refs + "\n\nA\n\nReal-Robot Details\n\nRobot and action space: RealMan RM-75 7-DoF manipulator with a "
                "parallel-jaw gripper at 15 Hz. The RealMan arm executes delta end-effector actions; the parallel-jaw gripper opens at the end.")
        cut = classify.cut_refs(body)
        self.assertNotIn("Some robot learning paper", cut); self.assertIn("RM-75", cut)
        sg = classify.suggest("Cross-View Action Consistency", a, body)
        self.assertIn("embod:single-arm", sg["sure"]); self.assertTrue("embod:gripper" in sg["sure"] or "embod:gripper" in sg["maybe"])

    def test_negated_modality_in_the_abstract_is_not_assigned(self):
        a = ("We learn a policy from a scene RGB image, language and proprioception, without camera labels, extrinsics, depth, "
             "or point-cloud inputs. Experiments on a Franka Panda arm.")
        sg = classify.suggest("Camera-Robust Policies", a, a)
        self.assertIn("modality:vision", sg["sure"]); self.assertNotIn("modality:point-cloud", sg["sure"]); self.assertNotIn("modality:depth", sg["sure"])

    def test_humanoid_paper(self):
        a = ("We propose a whole-body controller for humanoid robots. Reinforcement learning in simulation with sim-to-real transfer "
             "enables robust locomotion and motion tracking on a Unitree G1 humanoid robot.")
        sg = classify.suggest("HumanoidRL: Whole-Body Control for Humanoid Locomotion", a, a)
        self.assertEqual(sg["collection"], "Humanoid"); self.assertEqual(sg["sure"], ["method:rl", "embod:humanoid"])

    def test_human_video_and_mocap_are_the_papers_own_data_source(self):
        """method:human-video / method:mocap (v1.5): the abstract says the references come from video / mocap -> assigned;
        a body that only cites the human-video literature -> candidate."""
        a = ("We learn dexterous in-hand reorientation on a LEAP hand from egocentric human videos: hand poses are reconstructed "
             "with HaMeR and retargeted to the robot, then refined with reinforcement learning in simulation.")
        sg = classify.suggest("VideoDex", a, a + "\n\nExperiments. We reconstruct MANO hand poses from Ego4D clips.\n\nReferences\n[1] x.")
        self.assertEqual(sg["collection"], "Dex-Manipulation"); self.assertIn("method:human-video", sg["sure"]); self.assertIn("method:rl", sg["sure"])
        a = "We train a humanoid motion tracking policy on a Unitree G1 from AMASS motion capture data retargeted to the robot, using reinforcement learning."
        sg = classify.suggest("TrackG1", a, a)
        self.assertEqual(sg["collection"], "Humanoid"); self.assertEqual(sg["sure"], ["method:rl", "method:mocap", "embod:humanoid"])
        a = "We present a reinforcement learning controller for whole-body humanoid loco-manipulation on a Unitree G1 with a learned reward."
        body = a + ("\n\nRelated work. Several works learn from human videos [3,4]; human videos are also used for pretraining [5]. "
                    "Human videos remain noisy, and human-to-robot transfer is hard.\n\nExperiments. Unitree G1 humanoid robot.\n\nReferences\n[1] x.")
        sg = classify.suggest("G1Loco", a, body)
        self.assertNotIn("method:human-video", sg["sure"]); self.assertIn("method:human-video", sg["maybe"])

    def test_status_only_collection(self):
        a = ("We propose a differential evolution variant with an adaptive mutation strategy. Benchmarks on CEC 2017 functions show "
             "that the evolutionary algorithm outperforms particle swarm optimization.")
        sg = classify.suggest("Adaptive Differential Evolution", a, a)
        self.assertEqual(sg["collection"], "Evolution Algorithm"); self.assertEqual(sg["sure"], [])

    def test_default_collection(self):
        a = ("We introduce a technique for visualizing high-dimensional data by giving each datapoint a location in a two-dimensional map. "
             "The technique is a variation of Stochastic Neighbor Embedding.")
        sg = classify.suggest("Visualizing Data using t-SNE", a, a)
        self.assertEqual(sg["collection"], tx.DEFAULT_COLLECTION); self.assertEqual(sg["sure"], [])

    def test_survey_strips_hardware_and_goes_to_survey_home_too(self):
        a = "This survey reviews vision-language-action models for robot manipulation, covering architectures, datasets and benchmarks."
        sg = classify.suggest("A Survey on Vision-Language-Action Models for Robotic Manipulation", a, a)
        self.assertEqual((sg["collection"], sg["also"]), ("Dex-Manipulation", tx.SURVEY_HOME))
        self.assertEqual(sg["sure"], ["type:survey", "method:vla"])

    def test_curation_is_a_type_beside_the_method(self):
        a = ("Vision-language-action models are post-trained on newly collected demonstrations. We present a data curation framework "
             "that ranks post-training samples by local gradient compatibility and drops harmful ones.")
        sg = classify.suggest("RoboCurate: Curating VLA Post-Training Data", a, a)
        self.assertIn("type:curation", sg["sure"]); self.assertIn("method:vla", sg["sure"])
        sg = classify.suggest("DexVLA", ABSTRACT, BODY)
        self.assertNotIn("type:curation", sg["sure"])

    def test_benchmark_from_benchmarking_title_or_a_long_introduce_sentence(self):
        a = ("The field lacks a reproducible benchmark. To fill this gap, we present KitchenSim365, a comprehensive simulation "
             "benchmark for household mobile manipulation. We evaluate vision-language-action models such as pi0.")
        self.assertIn("type:benchmark", classify.suggest("KitchenSim365", a, a)["sure"])
        b = "We train and evaluate generalist policies on household tasks."
        self.assertIn("type:benchmark", classify.suggest("A Framework for Training and Benchmarking Generalist Robots", b, b)["sure"])

    def test_agentic_needs_an_llm_agent_not_an_rl_agent_or_a_vla(self):
        a = ("We build RoboPilot, an LLM agent that calls perception, planning and control tools, including VLA policies, "
             "verifies each step on a dual-arm robot and replans from execution feedback.")
        sg = classify.suggest("RoboPilot: Agentic Robot Manipulation", a, a)
        self.assertIn("method:agentic", sg["sure"]); self.assertNotIn("method:foundation-model", sg["sure"])
        rl = ("We train a reinforcement learning agent with PPO in simulation; the agent learns in-hand reorientation on a "
              "dexterous hand and transfers zero-shot to the real robot. Multi-agent baselines are compared.")
        self.assertNotIn("method:agentic", classify.suggest("In-Hand Reorientation with RL", rl, rl)["sure"])
        self.assertNotIn("method:agentic", classify.suggest("DexVLA", ABSTRACT, BODY)["sure"])

    def test_analysis_context_survives_the_rule_verdict(self):
        """llm.merge starts from the pre-relation context, so finish_rules() must not mutate what analyze() returned."""
        c = classify.analyze("DexVLA", ABSTRACT, BODY); before = (dict(c["fam_tags"]), dict(c["maybe"]))
        sg = classify.finish_rules(c)
        self.assertEqual((c["fam_tags"], c["maybe"]), before); self.assertNotIn("method:policy-learning", sg["sure"])   # excluded by vla in the verdict only

    def test_no_model_server_means_rules_plus_one_flag(self):
        dead = dict(kind="ollama", model="x", url="http://127.0.0.1:1", key="", timeout=1)
        sg = llm.suggest("DexVLA", ABSTRACT, BODY, cfg=dead)
        self.assertEqual(sg["sure"], classify.suggest("DexVLA", ABSTRACT, BODY)["sure"])
        self.assertEqual([f for f in sg["flags"] if f.startswith("rules only")], ["rules only: Ollama is not running at http://127.0.0.1:1 (start it, or set ZC_LLM=agent / off in .env)"])

    def test_a_pdf_without_a_text_extractor_is_judged_from_the_abstract_and_says_so(self):
        """`fetch` may download the PDF and still get no text (no pdftotext / pypdf): the flag depends on the text, not the file."""
        from unittest import mock
        from zotero_librarian import pipeline
        m = dict(slug="x", title="DexVLA", abstract=ABSTRACT, pdf_src="https://arxiv.org/pdf/x")
        with mock.patch.object(pipeline, "_text", return_value=""), mock.patch.object(llm, "settings", return_value=dict(AGENT, kind="off")):
            self.assertTrue(any(f.startswith("no full text") for f in pipeline.suggest_for(m)["flags"]))
            self.assertFalse(any(f.startswith("no full text") for f in pipeline.suggest_for(m, text=BODY)["flags"]))

    def test_check_tags_rejects_values_outside_the_vocabulary(self):
        with contextlib.redirect_stdout(io.StringIO()):                     # check_tags prints its warnings
            self.assertEqual(tx.check_tags(["method:vla", "embod:dex-hand", "status:to-read"]), [])
            self.assertEqual(len(tx.check_tags(["method:nope", "bare"])), 2)


class Status(unittest.TestCase):
    def test_tidy_adds_the_default_status_once(self):
        """tidy writes through the Web API, so it must add status:to-read itself (the connector does it for add)."""
        self.assertIn("status:" + tx.DEFAULT_STATUS, tx.with_status(["embod:dex-hand"]))
        self.assertEqual(tx.with_status(["embod:dex-hand"], have={"status:read", "notion"}), ["embod:dex-hand"])
        self.assertEqual(tx.with_status(["status:to-read-first", "method:rl"]).count("status:to-read-first"), 1)


class AgentAdjudication(unittest.TestCase):
    """ZC_LLM=agent: the script asks about the promotable candidates, the agent answers with --confirm."""
    def test_asks_only_about_promotable_candidates(self):
        sg = llm.suggest("DexVLA", ABSTRACT, BODY, cfg=AGENT)
        self.assertTrue(llm.pending(sg)); self.assertEqual(sg["agent_request"][0], ["tech:flow-matching"])
        self.assertIn("ADJUDICATE", sg["agent_request"][1]); self.assertIn("--confirm", sg["agent_request"][1])

    def test_confirm_promotes_and_keeps_the_collection(self):
        sg = llm.suggest("DexVLA", ABSTRACT, BODY, cfg=AGENT, confirm=["tech:flow-matching"])
        self.assertFalse(llm.pending(sg)); self.assertIn("tech:flow-matching", sg["sure"]); self.assertEqual(sg["collection"], "Dex-Manipulation")
        self.assertEqual(sg["llm"]["model"], "agent")

    def test_confirm_none_equals_rules_only(self):
        none = llm.suggest("DexVLA", ABSTRACT, BODY, cfg=AGENT, confirm=[])
        off = llm.suggest("DexVLA", ABSTRACT, BODY, cfg=dict(AGENT, kind="off"))
        self.assertEqual(none["sure"], off["sure"]); self.assertIn("not confirmed by the agent", none["maybe"]["tech:flow-matching"])

    def test_confirm_refuses_tags_it_did_not_ask_about(self):
        with self.assertRaises(RuntimeError): llm.suggest("DexVLA", ABSTRACT, BODY, cfg=AGENT, confirm=["base:pi0"])


if __name__ == "__main__": unittest.main()
