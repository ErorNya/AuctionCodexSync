"""Forever Flip Sync: several game installations as profiles, and the beta channel chosen from the
installed build when the player never chose one (T09, T15)."""

__import__('_setup')  # this repository and the addon's test helpers on the path
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import addon_update
import foreverflip_sync as helper
import profiles


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def test_an_old_single_game_becomes_the_first_profile_and_keeps_its_state(self):
        config = {'game': r'C:\World of Warcraft\_forever_', 'beta': True}
        self.assertTrue(profiles.migrate(config))
        self.assertEqual(config['installs'], [{'id': 'main', 'game': r'C:\World of Warcraft\_forever_'}])
        self.assertEqual(config['active'], 'main')
        self.assertTrue(config['beta'], 'other settings stay')
        self.assertFalse(profiles.migrate(config), 'a second run changes nothing')
        install = profiles.active_install(config)
        self.assertEqual(profiles.state_path(self.root, install), self.root / 'state.json',
                         'the first profile keeps the state.json of the single-install helper')
        self.assertEqual(profiles.migrate({}), False)

    def test_added_installs_have_their_own_files_and_the_last_cannot_be_removed(self):
        config = {'game': r'C:\A\_forever_'}
        second = profiles.add_install(config, r'D:\Games\WoW\_forever_')
        self.assertEqual(config['active'], second['id'])
        self.assertEqual(config['game'], r'D:\Games\WoW\_forever_', 'game follows the active profile')
        self.assertNotEqual(second['id'], 'main')
        self.assertEqual(profiles.add_install(config, 'd:\\games\\wow\\_forever_\\', activate=False), second,
                         'the same folder is not added twice')
        self.assertEqual(len(config['installs']), 2)
        path = profiles.state_path(self.root, second)
        self.assertEqual(path, self.root / 'profiles' / second['id'] / 'state.json')
        self.assertTrue(path.parent.is_dir())
        self.assertEqual(profiles.backups_folder(self.root, second).parent, path.parent)
        self.assertTrue(profiles.remove_install(config, second['id']))
        self.assertEqual(config['active'], 'main')
        self.assertEqual(config['game'], r'C:\A\_forever_')
        self.assertFalse(profiles.remove_install(config, 'main'), 'the last one stays')
        self.assertEqual(len(config['installs']), 1)

    def test_client_facts_are_read_from_build_info(self):
        game = self.root / 'World of Warcraft' / '_forever_'
        game.mkdir(parents=True)
        (game.parent / '.build.info').write_text(
            'Branch!STRING:0|Active!DEC:1|Version!STRING:0|Product!STRING:0\n'
            'eu|1|1.15.0.1|wow_classic_era\n'
            'eu|1|1.60.1.70938|wowf\n', encoding='utf-8')
        info = profiles.client_info(game)
        self.assertEqual(info, {'flavor': '_forever_', 'version': '1.60.1.70938', 'product': 'wowf', 'region': 'eu'})
        self.assertIn('1.60.1.70938', profiles.describe({'id': 'main', 'game': str(game)}))
        self.assertEqual(profiles.client_info(self.root / 'nothing')['version'], None)


class ForeverScopeTests(unittest.TestCase):
    def setUp(self):
        self.game = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory())) / '_forever_'
        self.accounts = self.game / 'WTF/Account'

    def save(self, account, body, addon='ForeverFlip'):
        path = self.accounts / account / 'SavedVariables' / (addon + '.lua')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'{addon}Data = {body}', encoding='utf-8-sig')
        return path

    def test_multiple_accounts_without_a_scan_and_removal_of_a_character(self):
        first = self.accounts / 'A' / '93' / 'Player-Family'
        first.mkdir(parents=True)
        (self.accounts / 'B' / '93' / 'Друг-Фамилия').mkdir(parents=True)
        self.save('A', '''{chars={
          ["EU Normal-Player"]={homeScope="EU Normal (HC)-Alliance"},
          ["US Roleplay-Друг"]={homeScope="US Roleplay-Horde"}
        }, markets={["EU Normal-Horde"]={}, ["EU Normal-Alliance"]={}, ["TW PvP-Neutral"]={}}}''')
        self.save('B', '''{chars={
          ["US Roleplay PvP-Друг"]={homeScope="US Roleplay PvP-Horde"},
          ["US Normal-Player"]={homeScope="US Normal-Alliance"}
        }}''')
        before = {'EU Normal (HC)-Alliance', 'US Roleplay PvP-Horde'}
        self.assertEqual(profiles.forever_scopes(self.game), before)
        with patch.object(pathlib.Path, 'open', side_effect=AssertionError('unchanged save')):
            self.assertEqual(profiles.forever_scopes(self.game), before)
        first.rmdir()
        self.assertEqual(profiles.forever_scopes(self.game), {'US Roleplay PvP-Horde'})

    def test_an_owner_with_the_surname_matches_the_games_folder(self):
        (self.accounts / 'A' / '93' / 'Lasqa-Twinpeaks').mkdir(parents=True)
        self.save('A', '''{chars={
          ["EU Normal-Lasqa Twinpeaks"]={homeScope="EU Normal-Alliance",
            ownedSnapshots={["EU Normal-Alliance"]={}, ["EU Normal-Neutral"]={}}}
        }}''')
        self.assertEqual(profiles.forever_scopes(self.game), {'EU Normal-Alliance', 'EU Normal-Neutral'})

    def test_only_the_current_home_and_its_own_neutral_operations(self):
        self.save('A', '''{chars={
          ["EU Normal-One"]={homeScope="EU Normal-Alliance",
            ownedSnapshots={["EU Normal-Neutral"]={}, ["EU Normal (HC)-Alliance"]={}},
            journal={{scope="TW PvP-Horde"}}},
          ["US PvP-Two"]={homeScope="US PvP-Horde"}
        }, markets={["TW PvP-Horde"]={}, ["US PvP-Neutral"]={}}}''')
        self.assertEqual(profiles.forever_scopes(self.game), {
            'EU Normal-Alliance', 'EU Normal-Neutral', 'US PvP-Horde'})

    def test_market_only_save_and_a_broken_account(self):
        saved = self.save('A', '''{["markets"]={["EU Normal-Alliance"]={}, ["EU Normal-Neutral"]={},
            ["?-Alliance"]={}, ["Silvermoon-Server"]={}, ["EU unknown (HC)-Horde"]={}},
            ["other"]={["TW PvP-Alliance"]={}}}''')
        self.save('B', '{chars={["EU Normal-Broken"]={homeScope="EU Normal-Horde"},')
        self.assertEqual(profiles.forever_scopes(self.game), {'EU Normal-Alliance', 'EU Normal-Neutral'})
        saved.write_text('ForeverFlipData={markets={["US PvP-Horde"]={}}}')
        self.assertEqual(profiles.forever_scopes(self.game), {'US PvP-Horde'})
        retail = self.game.with_name('_retail_')
        self.game.rename(retail)
        self.assertEqual(profiles.forever_scopes(retail), set())

    def test_owner_and_named_directory_both_constrain_the_market(self):
        (self.accounts / 'A' / 'EU Normal' / 'Player').mkdir(parents=True)
        self.save('A', '''{chars={
          ["EU Normal-Player"]={homeScope="US PvP-Horde"},
          ["US PvP-Player"]={homeScope="US PvP-Horde"}
        }, markets={["US PvP-Horde"]={}, ["EU Normal (HC)-Alliance"]={}}}''')
        self.assertEqual(profiles.forever_scopes(self.game), {'EU Normal (HC)-Alliance'})

    def test_large_legacy_save_only_uses_direct_market_keys(self):
        (self.accounts / 'A' / 'EU PvP' / 'Player').mkdir(parents=True)
        self.save('A', '''{
["markets"] = {
["EU PvP-Alliance"] = {
["history"] = {
["EU PvP-Horde"] = {
},
},
},
["US PvP-Alliance"] = {
},
},
["other"] = {
["EU PvP-Neutral"] = {
},
},
["data"] = "''' + 'a' * 2_000_000 + '"\n}\n')
        self.assertEqual(profiles.forever_scopes(self.game), {'EU PvP-Alliance'})

    def test_opaque_ids_alone_never_select_a_market(self):
        (self.accounts / 'A' / '93' / 'Player-Family').mkdir(parents=True)
        (self.accounts / 'A' / 'character-list-order.txt').write_text('Version: 2\n137 1000-0011AABB 1\n')
        self.assertEqual(profiles.forever_scopes(self.game), set())


class BetaChannelTests(unittest.TestCase):
    def test_an_installed_beta_chooses_the_beta_channel_until_the_player_chooses(self):
        self.assertEqual(addon_update.channel({}, '2.3.0-beta.1'), (True, True))
        self.assertEqual(addon_update.channel({}, '2.2.0'), (False, False))
        self.assertEqual(addon_update.channel({}, None), (False, False))
        self.assertEqual(addon_update.channel({'beta': False}, '2.3.0-beta.1'), (True, True),
                         'a saved False was the old default, not a choice')
        self.assertEqual(addon_update.channel({'beta': False, 'beta_by_user': True}, '2.3.0-beta.1'), (False, False))
        self.assertEqual(addon_update.channel({'beta': True}, '2.2.0'), (True, False))
        self.assertEqual(addon_update.channel({'beta': True, 'beta_by_user': False}, '2.3.0-beta.1'), (True, False))

    def test_the_automatic_choice_is_stored_as_not_the_players(self):
        config = {}
        self.assertTrue(helper.apply_beta_choice(config, {'beta_auto': True}))
        self.assertEqual(config, {'beta': True, 'beta_by_user': False})
        self.assertFalse(helper.apply_beta_choice(config, {'beta_auto': True}))
        self.assertFalse(helper.apply_beta_choice({}, {'beta_auto': False}))

    def test_late_beta_check_is_ignored_after_the_player_chose_stable(self):
        config = {'beta': False, 'beta_by_user': True}
        self.assertFalse(helper.apply_beta_choice(config, {'beta_auto': True}))
        self.assertEqual(config, {'beta': False, 'beta_by_user': True})

    def test_check_addon_reads_the_toc_and_offers_betas(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = pathlib.Path(tmp)
            folder = addon_update.addon_folder(game)
            folder.mkdir(parents=True)
            (folder / 'ForeverFlip.toc').write_text('## Interface: 16001\n## Version: 2.3.0-beta.1\n', encoding='utf-8')
            releases = [{'tag_name': 'v2.3.0-beta.2', 'prerelease': True,
                         'assets': [{'name': 'ForeverFlip-2.3.0-beta.2.zip', 'browser_download_url': 'https://github.com/x'}]}]
            original = addon_update.fetch_releases
            addon_update.fetch_releases = lambda *a, **k: releases
            try:
                status = helper.check_addon(game, {})
                chosen = helper.check_addon(game, {'beta': False, 'beta_by_user': True})
            finally:
                addon_update.fetch_releases = original
        self.assertEqual(status['installed'], '2.3.0-beta.1')
        self.assertTrue(status['beta'] and status['beta_auto'])
        self.assertEqual(status['release']['version'], '2.3.0-beta.2')
        self.assertIsNone(chosen['release'], 'the player chose stable releases')
        self.assertFalse(chosen['beta_auto'])
        self.assertIsNone(helper.LATEST[str(game)], 'no stable release: the addon is told of none')

    def test_the_newest_release_reaches_the_addons_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = pathlib.Path(tmp)
            folder = addon_update.addon_folder(game)
            folder.mkdir(parents=True)
            (folder / 'ForeverFlip.toc').write_text('## Interface: 16001\n## Version: 3.0.0\n', encoding='utf-8')
            releases = [{'tag_name': 'v3.1.0', 'html_url': 'https://github.com/r/releases/tag/v3.1.0',
                         'assets': [{'name': 'ForeverFlip-3.1.0.zip', 'browser_download_url': 'https://github.com/x'}]}]
            original = addon_update.fetch_releases
            addon_update.fetch_releases = lambda *a, **k: releases
            try:
                helper.check_addon(game, {})
            finally:
                addon_update.fetch_releases = original
        self.assertEqual(helper.LATEST[str(game)],
                         {'version': '3.1.0', 'beta': False, 'page': 'https://github.com/r/releases/tag/v3.1.0'})


if __name__ == '__main__':
    unittest.main()


class FallbackHouses(unittest.TestCase):
    """A save that names no character's house, while the game has character folders."""

    def game(self, tmp, pack=True, portal='EU'):
        game = pathlib.Path(tmp) / '_forever_'
        (game / 'WTF' / 'Account' / '1#1' / '93' / 'Lasqa-Twinpeaks').mkdir(parents=True)
        saved = game / 'WTF' / 'Account' / '1#1' / 'SavedVariables'
        saved.mkdir(parents=True)
        (saved / 'ForeverFlip.lua').write_text('ForeverFlipData = {\n["chars"] = {\n},\n["markets"] = {\n},\n}\n',
                                               encoding='utf-8')
        (game / 'WTF' / 'Config.wtf').write_text(f'SET portal "{portal}"\n', encoding='utf-8')
        if pack:
            data = game / 'Interface' / 'AddOns' / 'ForeverFlip_Official' / 'Data.lua'
            data.parent.mkdir(parents=True)
            data.write_text('local covered = {\n    ["EU Normal-Alliance"] = 1,\n    ["EU Normal-Neutral"] = 1,\n}\n',
                            encoding='utf-8')
        return game

    def test_remembered_houses_come_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = self.game(tmp)
            self.assertEqual(profiles.forever_scopes(game), set())
            self.assertEqual(profiles.fallback_scopes(game, ['EU Hardcore-Horde']), {'EU Hardcore-Horde'})

    def test_then_the_installed_price_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = self.game(tmp)
            self.assertEqual(profiles.fallback_scopes(game), {'EU Normal-Alliance', 'EU Normal-Neutral'})

    def test_then_the_regions_normal_houses(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = self.game(tmp, pack=False, portal='US')
            self.assertEqual(profiles.fallback_scopes(game),
                             {'US Normal-Alliance', 'US Normal-Horde', 'US Normal-Neutral'})

    def test_no_character_folder_no_houses(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = self.game(tmp)
            (game / 'WTF' / 'Account' / '1#1' / '93' / 'Lasqa-Twinpeaks').rmdir()
            (game / 'WTF' / 'Account' / '1#1' / '93').rmdir()
            self.assertEqual(profiles.fallback_scopes(game), set())

    def test_sync_remembers_found_houses_for_a_later_empty_save(self):
        import foreverflip_sync as helper
        with tempfile.TemporaryDirectory() as tmp:
            game = self.game(tmp, pack=False)
            with patch.object(profiles, 'forever_scopes', return_value={'EU Hardcore-Horde'}):
                self.assertEqual(helper.my_scopes(game), {'EU Hardcore-Horde', 'EU Hardcore-Neutral'})
            self.assertEqual(helper.my_scopes(game), {'EU Hardcore-Horde', 'EU Hardcore-Neutral'})
