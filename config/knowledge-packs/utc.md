# UTC timestamps with offsets

A naive datetime lacks enough timezone information to locate an instant unambiguously. Use datetime.now with timezone.utc for an aware timestamp. Serialize the offset and test that parsing preserves the same instant across a timezone conversion.
