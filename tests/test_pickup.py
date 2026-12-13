import unittest
import test_regressions as fixture


class PickupTests(unittest.TestCase):
    setUp = fixture.BillingRegressionTests.setUp
    staff_client = fixture.BillingRegressionTests.staff_client
    post = fixture.BillingRegressionTests.post

    def test_pickup(self):
        guest = fixture.application.app.test_client()
        path = '/website-pickup'
        self.assertEqual(guest.post(path).status_code, 302)
        self.assertEqual(self.client.post(path).status_code, 403)
        self.assertEqual(self.post(path, data={'enabled':'yes'}).status_code, 400)
        for value in (None, 0, 0, 1):
            if value is not None:
                self.assertEqual(self.post(path, data={'enabled':str(value)}).status_code, 302)
            response = guest.get('/api/pickup-status')
            self.assertEqual(response.json, {'enabled':value != 0})
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            self.assertEqual(response.headers['Access-Control-Allow-Origin'], '*')
            self.assertIn(b'Turn pickup on' if value == 0 else b'Turn pickup off', self.client.get('/').data)
