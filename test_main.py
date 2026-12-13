import unittest
from unittest.mock import patch, Mock
import main

ITEM = {'id': 1, 'title': 'Example Game (Steam) Giveaway', 'type': 'Game', 'status': 'Active', 'platforms': 'PC, Steam', 'worth': '$29.99', 'open_giveaway_url': 'https://www.gamerpower.com/open/example', 'description': 'Claim the full game for free.', 'end_date': 'N/A'}
GAME = {'id': 42, 'name': 'Example Game', 'genres': [{'name': 'Adventure'}], 'alternative_names': [{'name': 'Example Game Alternative'}], 'rating': 90, 'rating_count': 50, 'url': 'https://www.igdb.com/games/example-game'}

class Tests(unittest.TestCase):
    def test_title(self):
        self.assertEqual(main.clean_title(ITEM['title']), 'Example Game')
        self.assertEqual(main.clean_title('Example Game (Epic Games Store) Giveaway'), 'Example Game')
    def test_eligibility(self):
        self.assertTrue(main.eligible(ITEM))
        for updates in [{'type':'Loot'}, {'worth':'N/A'}, {'platforms':'Playstation 5'}, {'description':'Free weekend only'}, {'description':'Requires Amazon Prime'}, {'description':'Enter for a chance to win'}]:
            self.assertFalse(main.eligible(dict(ITEM, **updates)))
    def test_seen_cross_store_and_alias(self):
        h = {'games': {'42': {'giveaway_id': 1, 'names': ['examplegame', 'examplegamealternative'], 'status': 'reserved'}}}
        self.assertTrue(main.is_seen(h, ITEM))
        self.assertTrue(main.is_seen(h, dict(ITEM, id=2, title='Example Game (GOG) Giveaway')))
        self.assertTrue(main.is_seen(h, dict(ITEM, id=3, title='Example Game Alternative (Steam) Giveaway')))
        self.assertTrue(main.is_seen(h, dict(ITEM, id=4, title='Another name'), GAME))
        self.assertFalse(main.is_seen(h, dict(ITEM, id=5, title='Unrelated Game')))
    def test_igdb_fallback(self):
        self.assertEqual(main.score(GAME)[:3], (90, 50, 'IGDB user rating'))
    def test_reserve_before_send_and_retry_skip(self):
        h = {'games': {}}
        with patch.object(main, 'read_history', return_value=h), patch.object(main, 'feed', return_value=[ITEM]), patch.object(main, 'IGDB') as igdb, patch.object(main, 'persist') as persist, patch.object(main, 'discord', side_effect=RuntimeError('simulated uncertain delivery')) as discord:
            igdb.return_value.match.return_value = GAME
            with self.assertRaises(RuntimeError): main.run('live')
            self.assertEqual(h['games']['42']['status'], 'reserved')
            persist.assert_called_once()
            discord.assert_called_once()
            main.run('live')
            discord.assert_called_once()
    def test_exact_threshold_not_rounded(self):
        game = dict(GAME, external_games=[{'url':'https://store.steampowered.com/app/123/'}])
        response = Mock()
        response.json.return_value = {'response': {'query_summary':{'total_reviews':10000, 'total_positive':7999}}}
        with patch.object(main, 'api', return_value=response):
            self.assertLess(main.score(game)[0], 80)
    def test_new_steam_endpoint_and_no_rating_shopping(self):
        game = dict(GAME, external_games=[{'url':'https://store.steampowered.com/app/123/'}])
        response = Mock()
        response.json.return_value = {'query_summary': {'total_reviews': 100, 'total_positive': 79}}
        with patch.object(main, 'api', return_value=response) as api:
            self.assertEqual(main.score(game)[:3], (79, 100, 'Steam user reviews'))
            self.assertEqual(api.call_args.args[1], 'https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/')
            self.assertEqual(main.json.loads(api.call_args.kwargs['params']['input_json'])['languages'], ['all'])
    def test_read_only_json_retry(self):
        broken = Mock(status_code=200)
        broken.json.side_effect = ValueError('invalid json')
        good = Mock(status_code=200)
        good.json.return_value = {'ok': True}
        with patch.object(main, 'api', side_effect=[broken, good]) as api, patch.object(main.time, 'sleep'):
            self.assertEqual(main.read_json('GET', 'https://example.com/'), {'ok': True})
            self.assertEqual(api.call_count, 2)
    def test_extra_store_suffixes(self):
        for store in ('itchio', 'itch.io', 'IndieGala', 'Stove'):
            self.assertEqual(main.clean_title(f'Example Game ({store}) Giveaway'), 'Example Game')
    def test_dry_run_no_send(self):
        h = {'games': {}}
        with patch.object(main, 'read_history', return_value=h), patch.object(main, 'feed', return_value=[ITEM]), patch.object(main, 'IGDB') as igdb, patch.object(main, 'persist') as persist, patch.object(main, 'discord') as discord:
            igdb.return_value.match.return_value = GAME
            main.run('dry-run')
            persist.assert_not_called()
            discord.assert_not_called()
            self.assertEqual(h['games'], {})

if __name__ == '__main__': unittest.main()
